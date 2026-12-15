# Database schema

PostgreSQL 17 + PostGIS 3.6. All schema changes are Alembic migrations in
[backend/alembic/versions](../backend/alembic/versions). Never edit the database by hand.

## Conventions

* UUID primary keys (`gen_random_uuid()`), except `roles` (smallint identity) and the
  append-only `audit_logs` (bigint identity).
* `created_at` / `updated_at` are `timestamptz` defaulting to `now()`.
* Status columns are `VARCHAR` with `CHECK` constraints (allowed values in
  [backend/app/models/enums.py](../backend/app/models/enums.py)).
* Geometries: `geometry(MultiPolygon, 4326)`; GIST indexed. Point-in-polygon uses `ST_Covers`
  (true for points on the boundary, unlike `ST_Contains`).

## Entity overview

```
states 1─* districts 1─* tehsils 1─* villages 1─* village_aliases
                                       │
                                       ├─* village_maps 1─* map_versions 1─* map_control_points
                                       │                         │
                                       │                         └─* khasra_plots 1─* khasra_attributes
                                       └── current_published_version_id ──▶ map_versions
processing_jobs ─▶ map_versions / villages
users *─* roles (user_roles)
audit_logs ─▶ users
```

## Tables

### Administrative hierarchy
| Table | Key columns |
|---|---|
| `states` | `country` (e.g. `India`), `code` (`UP`), `name`, `lgd_code`; unique (`country`,`code`) |
| `districts` | `state_id`, `code`, `name`, `lgd_code`; unique (`state_id`,`code`) |
| `tehsils` | `district_id`, `code`, `name`, `lgd_code`; unique (`district_id`,`code`) |

`code` values for the seeded hierarchy come from the supplied village IDs
(`UP`, `SRE`, `DEO`). Government LGD codes are stored in nullable `lgd_code`
columns and are **not** invented.

### `villages`
| Column | Notes |
|---|---|
| `village_code` | Public unique ID, e.g. `UP-SRE-DEO-GOPALI` (unique B-tree); exposed as `village_id` in the API |
| `tehsil_id` | FK |
| `name`, `lgd_code` | |
| `boundary` | `MultiPolygon, 4326`, **nullable** until a validated boundary exists (GIST) |
| `boundary_source` | provenance of the boundary |
| `onboarding_status` | `pending_map` → `map_uploaded` → `georeferencing` → `digitizing` → `validating` → `published` (or `suspended`) |
| `is_active` | administrative enable flag |
| `current_published_version_id` | FK → `map_versions` (nullable); lookup only uses this version |

### `village_aliases`
`village_id`, `alias`, `language` (BCP-47, e.g. `hi`, `en`); unique (`village_id`,`alias`).

### `village_maps`
A logical cadastral map sheet for a village: `title`, `sheet_reference`,
`source_authority`, `source_description`, `created_by`.

### `map_versions`
One uploaded file and everything derived from it.

| Column | Notes |
|---|---|
| `village_map_id`, `version_number` | unique together |
| `original_file_key`, `original_filename`, `original_mime_type`, `original_size_bytes`, `original_sha256` | original preserved permanently; filename is display-only |
| `source_format` | detected from content: `pdf`, `jpeg`, `png`, `tiff`, `geojson`, `shapefile_zip` (M2) |
| `source_metadata` | JSONB facts read by GDAL/OGR: size, bands, layers, **embedded CRS as evidence**, warnings (M2) |
| `processed_raster_key` | GDAL-converted tiled GeoTIFF (no CRS assigned) |
| `preview_key` | PNG preview (M2) |
| `georeferenced_raster_key` | GeoTIFF output |
| `source_crs` | e.g. `EPSG:32644`; **NULL for unreferenced scans** — never assumed |
| `transformation_method` | `affine` initially; extensible |
| `transformation_params` | JSONB (coefficients, GDAL geotransform) |
| `georeference_rmse_m`, `checkpoint_rmse_m` | metres, computed in a projected CRS |
| `processing_status`, `validation_status`, `publication_status` | independent state machines |
| `validation_report` | JSONB |
| `uploaded_by`, `published_at`, `published_by` | |

### `map_control_points`
`map_version_id`, `label`, `pixel_x`, `pixel_y` (image space, origin top-left, y down),
`ground_x`, `ground_y`, `ground_crs`, `is_check_point` (independent check point,
excluded from the fit), `residual_x`, `residual_y`, `residual_m`.

### `khasra_plots`
`village_id`, `map_version_id`, `khasra_number` (as written), `khasra_number_normalized`
(search key), `geometry` (`MultiPolygon, 4326`, GIST), `area_sq_m` (computed in a projected CRS),
`digitization_method` (`manual`, `ocr_assisted`, `imported`), `validation_status`,
`verified_by`, `verified_at`.
Indexes: GIST(`geometry`), B-tree(`village_id`,`khasra_number_normalized`), B-tree(`map_version_id`).
Duplicate numbers are **not** blocked by a constraint (they can occur mid-digitization);
they are reported by validation and block publication.

### `khasra_attributes`
Key/value (`key`, `value` JSONB, `source`) per plot; unique (`plot_id`,`key`).

### `processing_jobs`
`job_type` (`raster_conversion`, `vector_inspection`), `status` (`queued`,`running`,`succeeded`,`failed`,`cancelled`), `progress`,
`map_version_id`, `village_id`, `celery_task_id`, `params`, `result`, `error_message`,
`created_by`, `started_at`, `finished_at`.

### `users`, `roles`, `user_roles`
`users`: `email` (unique, stored lower-case), `full_name`, `password_hash`, `is_active`, `last_login_at`.
`roles`: `name` unique — seeded `super_admin`, `admin`, `gis_operator`, `reviewer`.

### `audit_logs`
Append-only: `occurred_at`, `actor_user_id`, `action`, `entity_type`, `entity_id`,
`before`, `after` (JSONB), `ip_address`, `user_agent`, `request_id`.
Indexes on (`entity_type`,`entity_id`) and `occurred_at`.
