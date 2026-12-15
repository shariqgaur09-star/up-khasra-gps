# REST API

Interactive documentation (OpenAPI/Swagger) is served by the API at
`/api/docs` (ReDoc at `/api/redoc`, schema at `/api/openapi.json`). This page
summarises the contract and the conventions behind it.

## Conventions

* Base path `/api/v1`. All coordinates exposed by the API are EPSG:4326.
* `village_id` in paths and bodies is the public **village code**
  (`<STATE>-<DISTRICT>-<TEHSIL>-<VILLAGE>`, upper case, e.g. `UP-SRE-DEO-…`).
* `map_id` in admin map paths is the **map version id** (UUID).
* Errors always use one envelope:
  ```json
  {"error": {"code": "not_found", "message": "…", "details": null, "request_id": "…"}}
  ```
  Codes: `bad_request`, `validation_error` (422), `unauthorized` (401), `forbidden` (403),
  `not_found` (404), `conflict` / `invalid_state` (409), `payload_too_large` (413),
  `unsupported_file` (415), `rate_limited` (429, with `Retry-After`),
  `service_unavailable` (503), `internal_error` (500).
* Every response carries `X-Request-ID` (an incoming one is reused); it is also written
  to the audit log.
* Lists are paginated: `?limit=` (1–200, default 50) and `?offset=`; responses are
  `{"items": […], "total": n, "limit": l, "offset": o}`.

## Authentication

OAuth2 password flow with JWT bearer tokens (HS256, default lifetime 30 minutes).

```bash
curl -X POST /api/v1/auth/token -d username=admin@example.org -d 'password=…'
# → {"access_token": "…", "token_type": "bearer", "expires_in": 1800}
curl -H "Authorization: Bearer <token>" /api/v1/auth/me
```

* Passwords are hashed with argon2id; minimum length 12.
* Failed logins return a generic message and are audited (the password is never logged).
* Login is rate-limited per client IP and per email (default 10/minute). If the
  rate limiter (Redis) is down, login is refused with 503 rather than unlimited.
* Roles are read from the database on every request, so deactivating a user or
  removing a role takes effect immediately, even for unexpired tokens.
* Users are created with the CLI (there is no self-registration):
  ```bash
  docker compose run --rm migrate python -m app.cli create-user \
    --email admin@example.org --name "Admin Name" --role admin
  ```

| Role | Can |
|---|---|
| `super_admin` | everything |
| `admin` | manage village metadata; everything `gis_operator` can |
| `gis_operator` | upload maps, re-run processing |
| `reviewer` | read admin endpoints (village lists, maps, jobs) |

## Public endpoints

| Method & path | Description |
|---|---|
| `GET /health` | Readiness: database, PostGIS, Redis, object storage. 503 if any fails. |
| `GET /health/live` | Liveness. |
| `GET /villages` | Active villages. Filters: `state`, `district`, `tehsil` (codes), `status`, `published_only`, `q` (name/code/alias). `Cache-Control: public, max-age=60`. |
| `GET /villages/{village_id}` | Metadata, aliases, whether a boundary and a published map exist. Inactive villages return 404. |

| `GET /villages/detect?lat=&lng=&accuracy=` | Village at a position: `found`, `ambiguous`, `not_found`, `accuracy_too_low`. `no-store`. |
| `GET /villages/{village_id}/map` | Published map: version, bbox, plot-layer URL, cadastral image URL + corner coordinates, map accuracy. `ETag` = version id. |
| `GET /villages/{village_id}/map/image` | Cadastral raster preview (PNG) of the published version. |
| `GET /villages/{village_id}/plots[?bbox=w,s,e,n]` | Published plots as GeoJSON (EPSG:4326) with label points. `ETag` = version id. |
| `GET /khasra/lookup?lat=&lng=&accuracy=` | GPS → Khasra (see below). `no-store`. |
| `GET /khasra/search?village_id=&number=` | Exact then prefix matches on the normalised number (max 20). |
| `GET /khasra/{plot_id}` | Published plot: village, geometry, label point, neighbours (≤ 1 m), map version, map accuracy. |

Only data of a village's **current published version** is ever exposed; drafts,
superseded versions and inactive villages return 404. Unpublished villages are never
matched by GPS.

### GPS lookup (`GET /khasra/lookup`)

`lat` (−90…90), `lng` (−180…180) and `accuracy` (device-reported radius in metres,
> 0) are required. Accuracy classes (configurable, `GPS_ACCURACY_*`): `high` ≤ 5 m,
`normal` ≤ 10 m, `caution` ≤ 20 m, `improve` ≤ 50 m, `unreliable` > 50 m.

| `status` | Meaning |
|---|---|
| `match` | Exactly one plot contains the point, **no other plot within the accuracy radius**, accuracy ≤ 20 m. Only status where `plot` is set. |
| `multiple_candidates` | Point on a shared boundary (within 5 cm of more than one plot) or other plots within the accuracy radius. |
| `no_plot` | Inside a village but in no plot (e.g. an unnumbered road). |
| `improve_accuracy` | 20–50 m: candidates listed, no automatic match. |
| `accuracy_too_low` | > 50 m: village only, no plot claimed. |
| `ambiguous_village` | Published village boundaries overlap at the point. |
| `outside_coverage` | No published village covers the point. |

The response also carries the GPS fix and class, village, village candidates (incl.
villages within the accuracy radius), up to 10 plot candidates with distances,
map version, map accuracy (georeferencing RMSEs, `official_record_verified: false`)
and a disclaimer. GPS accuracy and map accuracy are reported separately.

## Admin endpoints (`/admin/*`, bearer token required)

| Method & path | Roles | Description |
|---|---|---|
| `GET /admin/villages` | staff | Like `/villages`, including inactive villages. |
| `POST /admin/villages` | admin | Create village metadata; missing state/district/tehsil are created. The village starts in `pending_map` with **no geometry**. 409 if the code exists. |
| `PUT /admin/villages/{village_id}` | admin | Partial update of `name`, `lgd_code`, `is_active`, `aliases` (replaces the list). Onboarding status cannot be set directly. |
| `GET /admin/villages/{village_id}/maps` | staff | Map sheets and their versions. |
| `POST /admin/maps/upload` | admin, gis_operator | Multipart upload (see below). 202 with the map version and its processing job. |
| `GET /admin/maps/{map_id}` | staff | A map version, including GDAL-derived `source_metadata`. |
| `POST /admin/maps/{map_id}/process` | admin, gis_operator | Re-queue processing (e.g. after a failure). 409 if a job is already queued/running. |
| `GET /admin/maps/{map_id}/preview` | staff | PNG preview of the processed raster (pixel space, for placing points). |
| `GET /admin/maps/{map_id}/control-points` | staff | Control and check points with saved residuals. |
| `POST /admin/maps/{map_id}/control-points` | admin, gis_operator | Replace **all** points (invalidates any saved georeferencing). |
| `POST /admin/maps/{map_id}/georeference` | admin, gis_operator | Fit, report residuals; save + queue GeoTIFF unless `dry_run`. |
| `GET /admin/jobs/{job_id}` | staff | Processing job status, progress, result and error message. |
| `POST /admin/villages/{village_id}/bhunaksha-sync` | admin, gis_operator | Start an automatic Bhu-Naksha import (`gis_code`, 14 digits). Returns a one-time relay path for the bookmarklet. |
| `GET /admin/bhunaksha-sync/{sync_id}` | admin, gis_operator | Progress, stage and final report (coverage, GPS check). |
| `GET /relay/{token}/next`, `POST /relay/{token}/results` | relay token | Used only by the bookmarklet on upbhunaksha.gov.in (CORS limited to that origin). |
| `POST /admin/maps/{map_id}/georeference/extent` | admin, gis_operator | Georeference an exact map export (e.g. Bhu-Naksha) from its extent: `bbox` [min_x, min_y, max_x, max_y], `crs`. Corners become control points, interior points check points. |
| `POST /admin/maps/{map_id}/plots/extract` | admin, gis_operator | Auto-detect plot outlines in a georeferenced image map and OCR the numbers (`ocr`, `line_threshold`, `min_area_px`, `replace_existing`). Creates *unverified* draft plots; unread numbers become `UNLABELLED-nnnn`, which blocks publication (`unlabelled_plot` validation error). OCR numbers below `OCR_MIN_CONFIDENCE` (default 60) are kept only as a hint attribute. |
| `GET /admin/maps/{map_id}/jobs` | staff | All processing jobs of a map version (newest first). |
| `GET /admin/maps/{map_id}/view` | staff | Image corners (lon/lat) and extent of a version for the editor map. |
| `GET /admin/audit-logs` | admin | Audit trail, newest first; filters `action` (prefix), `entity_type`, `entity_id`; paginated. |
| `GET /admin/users` | super_admin | Staff accounts with roles. |
| `POST /admin/users` | super_admin | Create an account (`email`, `full_name`, `password` ≥ 12, `roles`). |
| `PATCH /admin/users/{user_id}` | super_admin | Change `roles` / `is_active` (cannot demote or deactivate yourself). |

| `GET /admin/maps/{map_id}/plots` | staff | All plots of a version as GeoJSON (EPSG:4326). |
| `POST /admin/maps/{map_id}/plots` | admin, gis_operator | Digitize a plot (`khasra_number`, GeoJSON `geometry`, optional `auto_repair`). |
| `PATCH /admin/plots/{plot_id}` | admin, gis_operator | Change number and/or geometry (resets verification). |
| `DELETE /admin/plots/{plot_id}` | admin, gis_operator | Delete a plot. |
| `POST /admin/plots/{plot_id}/split` | admin, gis_operator | Split along a GeoJSON `LineString`; parts keep the original number until renumbered. |
| `POST /admin/maps/{map_id}/plots/merge` | admin, gis_operator | Merge adjacent plots under a new number. |
| `POST /admin/maps/{map_id}/plots/verify` | reviewer, admin | Human verification (not of plots you last edited). |
| `POST /admin/maps/{map_id}/digitization` | admin, gis_operator | Import a GeoJSON/Shapefile version's features as unverified plots (job). |
| `POST /admin/maps/{map_id}/validate` | admin, gis_operator, reviewer | Run geometry/numbering validation; store and return the report. |
| `POST /admin/maps/{map_id}/publish` | admin | Publish a validated version (`acknowledge_warnings` if warnings). |
| `POST /admin/villages/{village_id}/rollback` | admin | Restore a previously published version. |

### Digitization, validation and publishing

* Plots are edited only in **draft** versions: raster versions after georeferencing,
  vector versions after import. Geometry is GeoJSON in EPSG:4326 (x = longitude).
* Invalid geometry (e.g. self-intersection) is rejected with the reason. With
  `auto_repair: true` it is repaired and the repair reason is written to the audit log;
  imports never repair (validation reports the problem instead).
* Areas are geodesic (WGS 84 ellipsoid), in m². Khasra numbers are searched by a
  normalised key (Devanagari digits → ASCII, `12 / 3` → `12/3`, case-insensitive).
* Any edit sets the plot back to `unverified` and the version to `not_validated`.
  Verification follows the four-eyes principle: whoever last drew or numbered a plot
  cannot verify it.
* Import (`{"khasra_field": "...", "source_crs": "EPSG:..."}`): the operator must state
  the source CRS explicitly; if the file declares one, it must match (confirmation).
  Features without a number or polygon are skipped and listed in the job result.
* Once plots exist on a raster version, its control points/georeferencing are locked.
* Validation **errors** (block publication): no plots, invalid/self-intersecting
  geometry, missing or duplicate Khasra numbers, overlaps > 1 m², plots outside an
  official village boundary or outside the georeferenced map footprint (transformation
  errors), unverified plots. **Warnings** (must be acknowledged): overlap slivers,
  gaps > 1 m² (may be legitimate roads/water), implausible areas, missing or derived
  village boundary. Tolerances are configurable (`VALIDATION_*`).
* Publishing requires a validation made after the last change and no errors. The
  previous published version becomes `superseded`; the village points at the new
  version and becomes `published`. If the village has no official boundary, its
  boundary is derived from the published plots and labelled
  `derived_from_plots:<version id>` (re-derived on every publish/rollback). Official
  boundaries are never overwritten.
* Rollback restores any superseded version of the same village.

### Georeferencing

Points (`POST …/control-points`, body `{"points": [...]}`):

```json
{"label": "Tri-junction A", "pixel_x": 812.5, "pixel_y": 233.0,
 "ground_x": 77.61234, "ground_y": 29.95678, "ground_crs": "EPSG:4326", "is_check_point": false}
```

* Pixel coordinates use the GDAL convention: origin at the image's top-left corner,
  x = column, y = row downwards. They must lie inside the processed raster.
* Ground coordinates: **x = longitude/easting, y = latitude/northing** in `ground_crs`
  (`EPSG:<code>` only). Points may mix CRSs; each is checked against its CRS's area of
  use, which catches swapped lat/lon and degrees typed into a metric CRS.
* Check points (`is_check_point: true`) are never used in the fit; they measure
  independent accuracy.

Georeference (`POST …/georeference`):

```json
{"target_crs": "EPSG:32644", "method": "affine", "dry_run": true}
```

* `target_crs` is **required** — nothing is assumed. For `affine` it must be a projected
  CRS in metres (e.g. UTM 43N `EPSG:32643` / 44N `EPSG:32644`), so residuals are metres.
* `affine`: 6-parameter least-squares fit on ≥3 control points (warning at exactly 3:
  the fit is exact and RMSE 0 proves nothing; 6+ well-spread points recommended).
  Collinear points are rejected.
* `embedded`: confirms a GeoTIFF/GeoPDF's own georeferencing; `target_crs` must equal
  the embedded EPSG code. Validated with check points.
* The response lists per-point residuals (dx, dy, metres), control RMSE, check-point
  RMSE, the transformation parameters (GDAL geotransform, pixel size, rotation),
  `problems` and `warnings`.
* Saving requires: at least `GEOREF_MIN_CHECK_POINTS` (default 1) check points, control
  RMSE ≤ `GEOREF_MAX_RMSE_M` (5 m), check-point RMSE ≤ `GEOREF_MAX_CHECKPOINT_RMSE_M`
  (10 m). Otherwise 422 with the full evaluation in `error.details`.
* On save: `source_crs`, method, parameters and RMSEs are stored, residuals written to
  the points, the village moves to `georeferencing`, and a `georeference` job writes a
  GeoTIFF with the exact geotransform (no resampling) plus its WGS 84 footprint/bbox.
  If the points change before the job finishes, the job is cancelled as stale.
* Residuals describe agreement with the chosen points only; they do **not** certify the
  cadastral map or any boundary.

### Map upload

`POST /admin/maps/upload` (`multipart/form-data`)

| Field | Required | Notes |
|---|---|---|
| `file` | yes | PDF, JPEG, PNG, TIFF/GeoTIFF, GeoJSON (`.geojson`/`.json`), Shapefile `.zip` |
| `village_id` | yes | village code |
| `village_map_id` | no | add a new **version** to an existing sheet of this village |
| `title` | if new sheet | sheet title |
| `sheet_reference`, `source_authority`, `source_description` | no | provenance |

Validation performed synchronously:

* The format is detected from the file **content** (magic bytes) and must match the
  extension; the client's `Content-Type` is ignored. A VRT or other file disguised
  as a map is rejected with 415.
* Size limit `MAX_UPLOAD_BYTES` (default 200 MB) → 413. nginx enforces the same limit.
* Shapefile ZIPs are checked without extraction: exactly one `.shp` with `.shx` and
  `.dbf`; no path traversal, absolute paths, symlinks or encryption; entry count,
  total size and compression ratio limits (zip-bomb protection). A missing `.prj`
  is accepted with a warning (unknown CRS).
* Re-uploading a byte-identical file for the same village → 409 with the existing
  `map_version_id`.
* The original is stored permanently under a server-generated key
  (`villages/<code>/maps/<sheet>/<version>/original/<sha256>.<ext>`); the uploaded
  filename is kept only as display metadata.

Background processing (`processing_jobs`, Celery worker):

* **Raster** (`raster_conversion`): GDAL converts the source (PDF page 1 at 300 DPI)
  to a tiled, DEFLATE-compressed GeoTIFF with overviews, plus a PNG preview
  (≤ 2048 px). Rasters above `MAX_RASTER_PIXELS` are rejected.
* **Vector** (`vector_inspection`): layers, feature counts, geometry types, fields and
  extents are recorded. Plots are **not** created from them yet (Milestone 4, with
  human verification).
* **No CRS is ever assigned.** An embedded CRS (GeoTIFF, GeoPDF, `.prj`, GeoJSON) is
  reported in `source_metadata.embedded_crs` as evidence; `source_crs` stays `null`
  until an administrator confirms it during georeferencing (Milestone 3).
