# Architecture — UP Khasra GPS

> Informational GIS lookup tool. A GPS match **does not** establish legal ownership
> or legally certified land boundaries. See [Data accuracy](#9-data-accuracy-and-legal-position).

## 1. Purpose

Identify the Khasra (cadastral plot) number containing a user's GPS position,
without the user knowing the village name or Khasra number, for any village whose
cadastral map has been uploaded, georeferenced, digitized, validated and published
by an authorised administrator.

The system is **metadata-driven**: villages are database records. No village is
referenced in application code. Gopali and Sakarpur Mafi (Saharanpur / Deoband)
are seeded from a data file ([backend/app/seed/initial_metadata.json](../backend/app/seed/initial_metadata.json))
with status `pending_map` and **no boundary, coordinates or Khasra data**.

## 2. System context

```
              ┌──────────────────────────────────────────┐
 Browser/PWA ─┤ nginx (web)                              │
              │  • serves built React app                │
              │  • proxies /api → api:8000               │
              └───────────────┬──────────────────────────┘
                              │
              ┌───────────────▼──────────────┐     ┌────────────┐
              │ FastAPI (api)                │────▶│ Redis      │◀─┐
              │  controllers → services →    │     └────────────┘  │
              │  repositories → PostGIS      │                     │
              └───────┬──────────────┬───────┘     ┌────────────┐  │
                      │              └────────────▶│ MinIO (S3) │◀─┤
              ┌───────▼────────┐                   └────────────┘  │
              │ PostgreSQL 17  │◀──────────────────────────────────┤
              │ + PostGIS 3.6  │                   ┌────────────┐  │
              └────────────────┘                   │ Celery     │──┘
                                                   │ worker (M2)│  GDAL/OpenCV/OCR
                                                   └────────────┘
```

## 3. Modules (from the master prompt) and where they live

| Module | Location | Milestone |
|---|---|---|
| A. Frontend application | `frontend/` | M1 shell, M5 map viewer |
| B. Backend REST API | `backend/app/api/v1/` | M1 health, grows each milestone |
| C. Spatial database | `backend/app/models/`, `backend/alembic/` | M1 |
| D. Map ingestion | `backend/app/services/map_service.py`, `services/ingestion/`, `spatial/gdal.py`, `worker/` | M2 |
| E. Georeferencing | `backend/app/services/georeferencing_service.py`, `spatial/transform.py`, `spatial/crs.py` | M3 (UI in M6) |
| F. Polygon processing / digitization | `backend/app/services/digitization_service.py`, `spatial/geometry.py` | M4 (UI in M6) |
| G. Map validation & publication | `backend/app/services/validation_service.py`, `publication_service.py` | M4 |
| H. Village metadata management | `backend/app/services/village_service.py` | M2 (seed in M1) |
| I. Authentication & authorisation | `backend/app/core/security.py`, `services/auth_service.py`, `api/deps.py` | M2 (moved forward from M6) |
| J. Admin dashboard | `frontend/src/features/admin/` | M6 |
| K. Monitoring & audit logging | `backend/app/core/logging.py`, `services/audit_service.py` | logging M1, audit M2+ |

Folders are created only when a milestone implements them; empty placeholder
packages are deliberately avoided.

## 4. Backend layering

```
api/v1/endpoints/*.py   HTTP only: parse/validate request, call a service, map to schema
api/deps.py             Dependency injection (DB session, settings, current user)
services/               Business rules; no HTTP objects; testable in isolation
repositories/           SQLAlchemy queries; the only layer that builds SQL
models/                 SQLAlchemy ORM + GeoAlchemy2 geometry columns
schemas/                Pydantic request/response models (API contract)
core/                   Config, logging, error handling
spatial/ (M3+)          Pure GIS helpers: CRS handling, transforms, residuals
```

Rules:
* Controllers never import repositories directly.
* Spatial predicates (ST_Covers, ST_Intersects …) run **in PostGIS**, using GIST
  indexes, never by loading all geometries into Python.
* Background/long-running work (raster conversion, GDAL warps, OCR) runs in Celery,
  tracked in `processing_jobs`.

## 5. Technology decisions

| Decision | Choice | Rationale / alternatives |
|---|---|---|
| Python | 3.13 (Docker `python:3.13-slim-trixie`) | Debian trixie ships GDAL 3.10; all geo wheels available. |
| ORM access | **Sync** SQLAlchemy 2.1 + psycopg 3 | GeoAlchemy2, Alembic and Celery are simplest and most mature in sync mode; FastAPI runs sync endpoints in a threadpool. Async can be adopted per-endpoint later. |
| Geometry columns | GeoAlchemy2, `MULTIPOLYGON` SRID 4326 | API-facing coordinates are EPSG:4326. Metric operations use a projected CRS (see §8). |
| Enums | `VARCHAR` + `CHECK` constraints (non-native) | Adding states later is a simple migration; native PG enums are awkward to alter. |
| Primary keys | UUID for entities; public `village_code` (e.g. `UP-SRE-DEO-GOPALI`) | Codes are stable public identifiers; UUIDs avoid enumeration and support offline sync. The API's `village_id` is the `village_code`. |
| PostGIS image | `postgis/postgis:17-3.6` | Official image is **amd64 only**; on Apple Silicon it runs under Rosetta (`platform: linux/amd64`). Override with `POSTGIS_IMAGE` / `POSTGIS_PLATFORM`. |
| Object storage | MinIO via the S3 API; image `cgr.dev/chainguard/minio` pinned by digest | MinIO Inc. no longer publishes community images on Docker Hub/Quay. Chainguard's free image builds upstream MinIO from source. Storage code will use the generic S3 API so Garage/SeaweedFS/AWS S3 can replace it; a local filesystem backend is provided for development (M2). |
| Password hashing | argon2-cffi (M6) | passlib is unmaintained. |
| JWT | PyJWT (M6) | |
| Logging | structlog; JSON in production, console in development | Structured logs with request IDs. |
| Frontend | React 19, Vite 8, TypeScript 6.0 (strict), Tailwind 4, React Query 5, React Router 8, vite-plugin-pwa | TS 7 (native compiler) is not yet supported by typescript-eslint, so 6.0.x is pinned. |
| Maps | MapLibre GL JS + Turf.js (added in M5) | No Google APIs. OSM tiles only with attribution; production must use self-hosted or contracted tiles. |
| Lint/type | ruff + mypy (strict) / ESLint + `tsc --noEmit` | |

## 6. Map ingestion pipeline (M2)

```
upload (API) ──► validate (magic bytes, size, ZIP safety) ──► store original (write-once)
     │                                                          │
     └─► map_versions row + processing_jobs row ──commit──► Celery "maps" queue
                                                                │
worker: claim job (row lock) ─► download original ─► GDAL (subprocess, timeout, -if driver)
     ├─ raster: GeoTIFF (tiled, DEFLATE, overviews) + PNG preview ─► store derived files
     └─ vector: ogrinfo summary (layers, counts, geometry, fields, CRS)
     ─► update version + job (short transactions; GDAL never runs inside a transaction)
```

* `processing_jobs` is the source of truth; the Celery task id equals the job id.
  Tasks are idempotent (only `queued` jobs run; `running` jobs only on broker
  redelivery after a worker crash) and use late acknowledgement.
* If the queue is unavailable at upload time, the original and version are kept, the
  job is marked failed and the API returns 503; `POST /admin/maps/{id}/process` retries.
* GDAL is invoked as CLI tools with `-if <driver>` from the sniffed format,
  `GDAL_PAM_ENABLED=NO` and `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR`. This prevents
  disguised VRTs from reading local files and stops `.aux.xml`/world-file sidecars from
  silently giving a scanned image a coordinate system.
* Storage keys: `villages/<code>/maps/<sheet id>/<version id>/original/<sha256>.<ext>`
  and `…/derived/{processed.tif,preview.png}`.

### Georeferencing (M3)

Operators place control points (pixel ↔ ground) and independent check points. The
affine model `X = a0 + a1·px + a2·py, Y = b0 + b1·px + b2·py` is fitted by least squares
in an explicitly chosen metric projected CRS; its coefficients are exactly a GDAL
geotransform, so the georeferenced GeoTIFF is written with `gdal_translate -a_gt`
(pixels untouched). Ground points in other CRSs are transformed with PROJ
(`always_xy`). Further models plug into `TRANSFORMATIONS` without other changes.

## 7. GPS lookup design (M5)

Two-stage, index-driven:

1. **Village**: `ST_Covers(village.boundary, point)` restricted to active villages with a
   *published* map version (`current_published_version_id IS NOT NULL`). GIST index
   on `villages.boundary`. Zero → `NO_VILLAGE`; more than one → `AMBIGUOUS_VILLAGE` with candidates.
2. **Khasra**: query only `khasra_plots` where `map_version_id = village.current_published_version_id`,
   using the GIST index on `geometry`. Points on shared boundaries, and points whose
   accuracy circle intersects several plots, yield `MULTIPLE_CANDIDATES` — never a
   single definitive answer.

Points within 5 cm of a plot count as inside it (shared edges are never bit-identical
after reprojection), and candidates are searched within `max(accuracy, 0.5 m)`. Plots of
villages within the accuracy radius are included, so border positions are not forced
into one village. Lookup responses are `Cache-Control: no-store` (location is personal
data); published plots and images are cached with the version id as `ETag`.

Frontend: the locate flow needs a **secure context** (HTTPS or localhost) — browsers do
not expose geolocation otherwise. The map page (MapLibre, ~1 MB) is code-split; labels
are DOM markers (no glyph server); the basemap tile URL is configurable
(`VITE_BASEMAP_TILES`) because public OSM tiles are not for production load.

Accuracy thresholds (configurable, UX-only, **not** cadastral accuracy):
0–5 m high · 5–10 m normal · 10–20 m caution · 20–50 m request better fix · >50 m no automatic match.

## 8. Coordinate reference systems

* **API**: WGS 84 geographic, EPSG:4326, `(lng, lat)` order in GeoJSON.
* **Storage**: plot and boundary geometries are stored in EPSG:4326. The *source* CRS
  and transformation of every map version are preserved in `map_versions`
  (`source_crs`, `transformation_method`, `transformation_params`), and GCPs keep
  their ground CRS, so geometry can be re-derived.
* **Metric calculations** (areas, residuals in metres, gap/overlap tolerances) are
  done after transforming to a projected CRS. Default: **UTM zone 44N (EPSG:32644)**,
  which covers Saharanpur district (~77.5° E). It is configurable per map version
  because Uttar Pradesh spans UTM zones 43N–44N; the system must not assume one CRS for all maps.
* **Unreferenced scans** (JPG/PNG/PDF/plain TIFF) have **no CRS**. The system never
  assigns EPSG:4326 to them. A version cannot be published until it has an explicit,
  validated CRS and georeferencing with acceptable residuals.

## 9. Data accuracy and legal position

The UI and API keep four accuracies distinct:

1. GPS measurement accuracy (device-reported, metres).
2. Georeferencing accuracy (GCP/check-point RMSE, metres).
3. Polygon digitization accuracy (operator/OCR-assisted, recorded per plot).
4. Official cadastral record verification (external; this system does not certify it).

Every map version stores provenance (source authority, original file hash, uploader)
and its validation history. OCR output is never authoritative without human verification.

## 10. Security model

Implemented (M2): JWT access tokens (HS256, 30 min), roles loaded from the database
on every request, RBAC (`super_admin`, `admin`, `gis_operator`, `reviewer`), argon2id
password hashing with timing-equalised failures, every `/api/v1/admin/*` route
protected, Redis rate limiting on login and upload (fails closed), content-based file
type detection, size limits at nginx, middleware and service level, ZIP-bomb and
path-traversal checks, write-once originals with server-generated keys, audit log of
state changes with actor/IP/request id, secrets only via environment, CORS allow-list.
In `production`, the API refuses to start with default or short secrets.

Planned: refresh tokens/revocation, HTTPS termination guide, scoped MinIO credentials
provisioning, security headers review (M6).

## 10a. Operations (M6)

* **Admin UI** is a lazily loaded part of the same SPA (`/admin`); the JWT lives in
  `sessionStorage` and every admin request is re-authorised server-side.
* **Offline**: the service worker precaches the app shell and map chunks; village maps
  are saved explicitly to IndexedDB with version and sync date, re-synchronised on
  reconnect; offline lookups apply the same match rules and are labelled as estimates.
* **HTTPS**: nginx serves 8443 with mounted certificates (or a generated self-signed
  one for development/LAN testing).
* **Metrics**: Prometheus `/metrics` on the internal API port (route templates as labels).
* **Backups**: `scripts/backup.sh` / `scripts/restore.sh` (pg_dump + bucket mirror,
  checksums, retention, verified restore). See [DEPLOYMENT.md](DEPLOYMENT.md).

## 11. Risks and dependencies

| Risk | Impact | Mitigation |
|---|---|---|
| Real village maps/boundaries not yet available | Lookup cannot return real results | Build the full pipeline; use **synthetic** fixtures in tests only; villages stay `pending_map`. |
| Scanned cadastral maps have unknown/local projections and paper distortion | Large georeferencing error | GCP + check-point residuals, affine first, pluggable polynomial/TPS later; publish gate on RMSE. |
| Village boundaries may not be available separately | Stage A lookup impossible | Derive boundary from union of validated plots (recorded as derived), or upload an official boundary. |
| MinIO community image distribution changes | Deployment breaks | S3-generic code; digest-pinned image; alternatives documented. |
| Official PostGIS image is amd64-only | Slower on ARM | Rosetta emulation in development; `POSTGIS_IMAGE` override. |
| Public OSM tile servers have usage limits | Production outage / policy violation | Configurable tile URL; self-host for production. |
| Users interpret a result as a legal record | Legal/ethical harm | Persistent disclaimer; status + candidates instead of false certainty. |
| Malicious or malformed uploads exploit format drivers | Worker compromise / DoS | Forced drivers, subprocess timeouts, pixel and ZIP limits, non-root containers. Further isolation (seccomp, separate worker network) recommended for production. |

## 12. Repository layout

```
backend/            FastAPI service (app/, alembic/, tests/, Dockerfile)
frontend/           React PWA (src/, public/, Dockerfile)
deploy/nginx/       nginx config for the web container
docs/               Architecture, database, milestones
docker-compose.yml  Local/production-like stack
.github/workflows/  CI
```
