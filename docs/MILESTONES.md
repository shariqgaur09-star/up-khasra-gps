# Development plan and milestone checklist

Status legend: `[x]` implemented **and** verified by tests or a running stack · `[ ]` not done.

## Milestone 1 — Foundation ✅

- [x] Inspect repository (only `master_prompt.md`, `.github/copilot-instructions.md` and an empty `test` file existed; the empty file was removed)
- [x] Architecture, technology decisions, schema, plan ([ARCHITECTURE.md](ARCHITECTURE.md), [DATABASE.md](DATABASE.md))
- [x] Backend: FastAPI app factory, environment settings, structured logging, request IDs, consistent error envelope
- [x] SQLAlchemy/GeoAlchemy2 models for all 14 required tables (+ `user_roles` join table)
- [x] Alembic initial migration: PostGIS extension, GIST indexes, B-tree indexes, CHECK constraints, circular FK handled
- [x] Idempotent seed command: 4 roles + Gopali and Sakarpur Mafi as `pending_map`, no geometry
- [x] `GET /api/v1/health` (readiness: DB, PostGIS, Redis; 503 when degraded) and `GET /api/v1/health/live`
- [x] Backend tests: 38 passing at the end of M1 (health, migrations/indexes/drift/downgrade, seed, synthetic spatial predicates, config)
- [x] Frontend: Vite + React + strict TS + Tailwind + React Query + Router + PWA (app-shell service worker, manifest, icons)
- [x] Frontend home page with live system status and legal disclaimer; 11 Vitest/RTL tests passing
- [x] Docker Compose: PostGIS, Redis, MinIO (+ bucket init), migrate job, API, web (nginx); all healthy
- [x] GitHub Actions CI: lint, type-check, tests, build, compose smoke test

## Milestone 2 — Villages, auth, upload, storage, jobs ✅

Decision: JWT authentication and RBAC were **brought forward from Milestone 6**, because
admin write endpoints must never ship unauthenticated.

- [x] Public village APIs (`GET /villages`, `GET /villages/{id}`): pagination, filters, alias search, `Cache-Control`
- [x] Admin village APIs: list incl. inactive, create (hierarchy auto-created), partial update, map listing
- [x] JWT login (`/auth/token`, `/auth/me`), argon2id hashing, RBAC (`super_admin`/`admin`/`gis_operator`/`reviewer`), `create-user` CLI
- [x] Redis rate limiting on login and upload (fails closed)
- [x] Audit log for login (success/failure), village create/update/seed, map upload/reprocess, user creation
- [x] Storage abstraction: local filesystem + S3 (MinIO); write-once originals; validated server-side keys
- [x] Map upload: magic-byte detection matching extension, size limit (app + middleware + nginx), SHA-256, duplicate detection, map sheets and versions, provenance fields, Shapefile-ZIP safety checks
- [x] Celery worker + `processing_jobs` state machine; idempotent, redelivery-safe; `GET /admin/jobs/{id}`, `POST /admin/maps/{id}/process`
- [x] GDAL raster conversion (PDF/JPEG/PNG/TIFF → tiled GeoTIFF + overviews + PNG preview), pixel-count guard
- [x] Vector inspection (GeoJSON, Shapefile ZIP): layers, counts, geometry types, fields, embedded CRS
- [x] Embedded CRS recorded as evidence only; `source_crs` never assumed
- [x] Migration 0002 (source format, source metadata, preview key, job-type constraint)
- [x] Frontend: public village coverage page with search and pagination; PWA auto-update
- [x] Tests: backend 161 (incl. GDAL processing, S3 against MinIO); frontend 14
- Not done here (by plan): importing vector features as Khasra plots (M4), refresh tokens and login UI (M6)

## Milestone 3 — Georeferencing ✅ (backend)
- [x] Control/check point management (replace-all, list) with pixel-bounds, CRS (`EPSG:` only) and area-of-use validation
- [x] Affine least-squares fit; per-point residuals, control RMSE and independent check-point RMSE in metres
- [x] Pluggable transformation registry (`app/spatial/transform.py`); explicit metric projected target CRS required
- [x] "Embedded" method: explicit confirmation of GeoTIFF/GeoPDF georeferencing, validated by check points
- [x] Configurable acceptance thresholds; dry-run evaluation; saving refused when thresholds fail
- [x] Worker job writes the georeferenced GeoTIFF with the exact geotransform (no resampling) + WGS 84 footprint; stale jobs cancelled
- [x] Preview download endpoint; changing points invalidates saved georeferencing; audit entries
- [x] Migration 0003; 44 new tests (205 backend total), also passing on GDAL 3.8 (CI) and 3.10 (Docker)
- [ ] Georeferencing workspace **UI** — moved to Milestone 6 with the admin dashboard, since it needs the login UI. The API is complete for it.
- [ ] Higher-order polynomial / thin-plate-spline transformations (interface ready; add when real maps show the need)

## Milestone 4 — Digitization, validation, publishing ✅ (backend)
- [x] Plot create / edit / delete / split / merge (GeoJSON, EPSG:4326, geodesic areas); opt-in, audited geometry repair
- [x] Khasra number normalisation (Devanagari digits, spacing) for search and duplicate detection
- [x] Human verification by reviewers with the four-eyes rule; any edit resets verification
- [x] Import of GeoJSON/Shapefile features as unverified plots (worker job), with explicit source-CRS confirmation
- [x] PostGIS validation: invalid/self-intersecting geometry, missing/duplicate numbers, overlaps, gaps, outside official village boundary, outside georeferenced footprint, implausible areas, unverified plots; numerical-noise handling for shared edges
- [x] Publish (admin; fresh error-free validation; acknowledged warnings), supersede, rollback; derived village boundary labelled as such; audit trail
- [x] Georeferencing locked once plots exist; published versions immutable
- [x] Migration 0004; 20 new tests (225 backend total; also passing on GDAL 3.8)
- [ ] Digitizing editor **UI** — Milestone 6 (admin dashboard)
- [ ] Optional OpenCV/Tesseract assistance — deferred until real scans exist to tune it (never authoritative)
- [ ] Upload of an official village boundary file — not yet (boundaries are derived from plots)

## Milestone 5 — Lookup and viewer ✅
- [x] Two-stage indexed lookup (`ST_Covers` village → published plots only) with explicit statuses and candidates; accuracy bands; boundary/near-plot/border-village handling; no definitive answer when several plots are plausible
- [x] `villages/detect`, `khasra/lookup`, `khasra/search`, `khasra/{id}` (neighbours), `villages/{id}/plots` (GeoJSON, bbox, ETag), `villages/{id}/map` (+ image)
- [x] Derived village boundaries close numerical cracks and fill enclosed holes (roads inside a village → `no_plot`)
- [x] Frontend: GPS permission/locate flow, result card (village, tehsil, district, Khasra, coordinates, accuracy, map version, status), candidate list
- [x] MapLibre viewer (lazy-loaded): basemap, cadastral raster overlay, plots, labels at zoom ≥ 17, GPS point + Turf accuracy circle, highlight + zoom, map-click selection, search, neighbours, layer toggles, legend, WebGL fallback
- [x] SYNTHETIC demo village built through the real pipeline (`make demo`, refused in production)
- [x] Playwright E2E (`make e2e`): GPS → village → Khasra → map → selection; boundary ambiguity; permission denied — also in CI
- [x] Fixes found during M5: exact georeferenced footprint (gdalinfo extent is rounded), locked reads refresh rows, image `Content-Length`, MapLibre worker bundling + `.mjs` MIME type, secure-context message for geolocation
- [x] Tests: backend 256, frontend 30, E2E 3

## Milestone 6 — Admin, auth, audit, offline, ops ✅
- [x] Admin dashboard (lazy-loaded): sign-in, role-aware navigation, villages (list/create), map sheets & versions, upload, rollback
- [x] Georeferencing workspace UI: click preview to place points, enter coordinates, check points, CRS, residual check, save
- [x] Digitizing UI: draw plots on the georeferenced map, select/rename/delete, reviewer verification, vector import with CRS confirmation
- [x] Validate & publish UI with warning acknowledgement; live job status polling; retry failed processing
- [x] Users & roles UI/API (super_admin; self-lockout protection); audit log UI/API with filters
- [x] Offline PWA: save village maps to the device (IndexedDB) with version + sync date, auto re-sync on reconnect, labelled offline GPS lookup, offline indicator, precached app shell and map chunks
- [x] HTTPS on 8443 (mounted certs, or self-signed for local/LAN testing) — required for GPS
- [x] Prometheus metrics (internal only), structured logs, health checks
- [x] Backups (DB dump + bucket mirror, checksums, retention) with verified restore; restore script
- [x] Production deployment guide ([DEPLOYMENT.md](DEPLOYMENT.md))
- [x] Tests: backend 262, frontend 42, E2E 5 (incl. admin and offline); CI runs E2E and backup verification
- Not done: refresh tokens (30-min access tokens, re-login required); split/merge in the UI (API only); OCR assistance; vector tiles for very large villages

## Next steps (beyond the six milestones)
- [ ] Upload and validate the real Gopali and Sakarpur Mafi cadastral maps; tune georeferencing/validation thresholds with the revenue/GIS team
- [ ] Refresh tokens and self-service password change
- [x] Automatic plot-boundary extraction from map images + OCR of plot numbers (drafts, human-verified)
- [x] Manual coordinate entry on the lookup page
- [x] One-click automatic village import from Bhu-Naksha (Gopali: 100% plot coverage, 0 wrong of 599 GPS test points)
- [ ] Split/merge tools in the digitizing UI
- [ ] Official village boundary upload; vector tiles for very large villages
