# UP Khasra GPS

GPS-based Khasra (cadastral plot) lookup platform for Uttar Pradesh, India.

> **Informational tool only.** A GPS match does not establish legal ownership or
> legally certified land boundaries. Always verify with official revenue records.

The platform is **metadata-driven**: villages are onboarded through data
(upload → georeference → digitize → validate → publish), never by changing code.
The initial villages — **Gopali** (`UP-SRE-DEO-GOPALI`) and **Sakarpur Mafi**
(`UP-SRE-DEO-SAKARPUR-MAFI`), Deoband tehsil, Saharanpur district — are seeded as
metadata only, with status `pending_map`. No boundaries, coordinates or Khasra
records have been invented; they will come from real source maps.

## Status

**All six milestones are implemented** (see [docs/MILESTONES.md](docs/MILESTONES.md)):
map upload → georeferencing → digitization → validation → publication, two-stage GPS
lookup, map viewer, search, admin dashboard, offline use, HTTPS, metrics and backups.
No real village is published yet: Gopali and Sakarpur Mafi await their official
cadastral maps. A clearly labelled **synthetic** demo village can be published locally
to try everything (see below).

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Modules, layering, technology decisions, CRS policy, risks |
| [docs/DATABASE.md](docs/DATABASE.md) | Schema and index design |
| [docs/API.md](docs/API.md) | REST API, authentication, roles, upload rules |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Production deployment, TLS, backups, monitoring, security checklist |
| [docs/MILESTONES.md](docs/MILESTONES.md) | Development plan and checklist |

## Stack

FastAPI · SQLAlchemy 2 · GeoAlchemy2 · Alembic · PostgreSQL 17 + PostGIS 3.6 · Redis ·
MinIO · React 19 · TypeScript (strict) · Vite · Tailwind · React Query · React Router · PWA ·
nginx · Docker Compose · GitHub Actions.

## Quick start

Prerequisites: Docker with Compose v2 (Docker Desktop, or on macOS
`brew install colima docker docker-compose && colima start --vz-rosetta`), and
Node 24 for frontend development.

```bash
cp .env.example .env          # then replace every "change-me" value
make up                       # or: docker compose up -d --build --wait
```

| URL | Service |
|---|---|
| http://localhost:8080 | Web app (nginx, proxies `/api`) |
| https://localhost:8443 | Same over HTTPS (self-signed in development; needed for GPS on phones) |
| http://localhost:8080/admin | Admin dashboard |
| http://localhost:8080/api/v1/health | Readiness (DB, PostGIS, Redis, storage) |
| http://localhost:8080/villages | Public village coverage page |
| http://localhost:8000/api/docs | OpenAPI / Swagger UI (direct to API) |
| http://localhost:9001 | MinIO console |

`make up` runs the one-shot `migrate` service (`alembic upgrade head` + idempotent
seed) before the API and the Celery `worker` start.

### Create an administrator

There is no self-registration. Create staff users with the CLI (the password is
prompted for, or read from stdin with `--password-stdin`; never pass it as an argument):

```bash
docker compose run --rm migrate python -m app.cli create-user \
  --email you@example.org --name "Your Name" --role admin
```

Roles: `super_admin`, `admin`, `gis_operator`, `reviewer` (see [docs/API.md](docs/API.md)).
Then sign in at http://localhost:8080/admin. Further users can be created there
(Users page, super_admin only).

### Upload a cadastral map

```bash
TOKEN=$(curl -s -X POST localhost:8080/api/v1/auth/token \
  -d username=you@example.org --data-urlencode 'password=…' | jq -r .access_token)
curl -X POST localhost:8080/api/v1/admin/maps/upload -H "Authorization: Bearer $TOKEN" \
  -F village_id=<VILLAGE-CODE> -F "title=Revenue map sheet 1" \
  -F "source_authority=<issuing office>" -F file=@sheet1.pdf
curl -H "Authorization: Bearer $TOKEN" localhost:8080/api/v1/admin/jobs/<job id>
```

The original is kept permanently; the worker produces a processing GeoTIFF and a
preview. No coordinate system is assigned to scanned maps — that happens during
georeferencing (Milestone 3).

> **Apple Silicon:** the official `postgis/postgis` image is amd64-only and runs
> under Rosetta. To use a native arm64 build set `POSTGIS_IMAGE` / `POSTGIS_PLATFORM`
> in `.env` (see `.env.example`).

### Frontend development (hot reload)

```bash
cd frontend
npm ci
npm run dev                   # http://localhost:5173, proxies /api to localhost:8000
```

## Try the GPS lookup with the synthetic demo village

No real village has a published map yet. To see the whole user flow, publish the
clearly labelled **synthetic** demo village (fabricated test data in the Indian Ocean
at 81°E, 0°N; refused in production):

```bash
make demo          # prints sample positions (lat/lng) inside, between and outside plots
make demo-remove   # delete it again
```

Then open http://localhost:8080/locate. Your real position is not in the demo
village, so simulate one: Chrome DevTools → ⋮ → More tools → **Sensors** → Location →
custom lat/lng from `make demo` (e.g. `inside_syn_1`), then "Use my location".
Or open a map directly: http://localhost:8080/villages/SYNTHETIC-DEMO-VILLAGE/map

> Browsers only allow GPS on **HTTPS or localhost**. For a phone on your LAN, add the
> computer's LAN IP to `TLS_HOSTNAMES` in `.env`, recreate the certificate
> (`docker compose down web && docker volume rm up-khasra-gps_webcerts && make up`) and
> open `https://<LAN-IP>:8443` (accept the self-signed certificate warning once). The
> computer's firewall must allow incoming connections on port 8443.

## Fastest route: automatic import from Bhu-Naksha (one click per village)

1. Once: Admin → **Bhu-Naksha import**, drag the **Khasra export** button to the bookmarks bar.
2. Admin → Villages → the village → **Automatic import from Bhu-Naksha**: enter the 14-digit
   Bhu-Naksha village code (district + tehsil + village, Gopali = `13200704110216`) → copy the
   one-time code.
3. On upbhunaksha.gov.in click the bookmark → **Sync with Khasra GPS…** → paste the code. Keep
   the tab open (Gopali: ~20 min; keep the computer awake).

The app then downloads the village map, georeferences it from its exact extent, traces every
plot, asks Bhu-Naksha for each plot's number (and at every printed label), resolves missing or
merged plots region by region from sharp close-ups, closes gaps, and checks random GPS points
against Bhu-Naksha. The report shows coverage and GPS accuracy. Gopali: 1652/1652 plot numbers
(100%), 0 wrong of 599 random GPS points (6 within 1.5 m of a boundary, answered as "possible
plots"). All plots stay drafts until a reviewer verifies them. The server never contacts
Bhu-Naksha itself; the bookmarklet relays requests in the administrator's own session, two at
a time. Make sure your use of Bhu-Naksha data is permitted.

## From a map image to GPS lookup (one village)

1. **Upload** the map image (PNG/JPG/PDF/TIFF) on the village page.
2. **Georeference**: click 4–6 recognisable points on the image and type their
   coordinates. For Bhu-Naksha screenshots press *Use Bhu-Naksha coordinates (UTM 44N)*
   and copy the numbers Bhu-Naksha shows under the mouse (top right) — confirm the CRS
   with your GIS team. Mark at least one point as a check point.
3. **Auto-detect plots**: finds every plot outline between the boundary lines and reads
   plot numbers with OCR. Plots whose number could not be read are called
   `UNLABELLED-0001`, … — use *Next unlabelled plot* / *Save & next* to type them.
4. **Verify** (a second person, reviewer role), **validate**, **publish**.
5. **Look up**: "Use my location", or type coordinates (e.g. pasted from Google Maps)
   on the *Find my Khasra* page.

Automatic results are drafts: boundary lines crossed by text can merge two plots and
OCR can misread numbers, so every plot is checked against the source map before it is
published.

## Offline use

On a village map page, **Save for offline use** stores that village's published plots
on the device with its map version and save date. Without a connection, "Use my
location" answers from saved maps and labels the result as an offline estimate. Saved
maps re-synchronise automatically when the connection returns.

## Operations

```bash
make backup          # DB dump + object storage mirror -> backups/<timestamp>/
make backup-verify   # restore latest backup into a scratch DB and compare counts
curl http://127.0.0.1:8000/metrics   # Prometheus metrics (not exposed through nginx)
```

## Tests and checks

```bash
make test-backend     # pytest against the compose PostGIS + Redis (stack must be up)
make lint-backend     # ruff + mypy --strict
make test-frontend    # vitest + React Testing Library
make lint-frontend    # eslint + tsc
make build-frontend   # production build incl. service worker
make check            # all of the above
make e2e              # Playwright browser tests (stack must be up; seeds the demo village)
```

Backend tests create and drop their own scratch databases; they never touch the
application database. Spatial tests use **synthetic** geometry near 0°N 0°E and
synthetic map files generated with GDAL at test time (clearly labelled in
`backend/tests/synthetic_data.py` and `backend/tests/synthetic_files.py`), never real
village data. `make test-backend` also runs the S3 storage test against the compose MinIO.

## Database migrations

```bash
make migrate                                                     # apply
docker compose run --rm migrate alembic revision --autogenerate -m "describe change"
```

Review every autogenerated migration. A test (`test_models_and_migrations_are_in_sync`)
fails if models and migrations drift apart.

## Adding a village

Through the API (admin role): `POST /api/v1/admin/villages` — see [docs/API.md](docs/API.md).
Or in bulk from a metadata file with the same schema as
[backend/app/seed/initial_metadata.json](backend/app/seed/initial_metadata.json):

```bash
docker compose run --rm -v "$PWD/my_villages.json:/tmp/v.json:ro" migrate \
  python -m app.cli seed --file /tmp/v.json
```

## Configuration

All configuration is via environment variables (see [.env.example](.env.example)).
With `ENVIRONMENT=production` the API refuses to start with the default or a short
`SECRET_KEY`, or with a wildcard CORS origin. Never commit `.env`.

## Repository layout

```
backend/            FastAPI service: app/ (api, core, db, models, schemas, services,
                    repositories, seed), alembic/, tests/
frontend/           React PWA: src/ (api, components, pages, test)
deploy/nginx/       nginx configuration for the web container
docs/               Architecture, database, milestones
.github/workflows/  CI (lint, type-check, tests, build, compose smoke test)
```
