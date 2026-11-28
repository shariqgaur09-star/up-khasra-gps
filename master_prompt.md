MASTER PROJECT PROMPT
Build an Enterprise-Grade GPS-Based Khasra Lookup Platform for Uttar Pradesh, India

Act as a Principal Software Architect, Senior GIS Engineer, Python Backend Engineer, React/TypeScript Engineer, Database Architect, DevOps Engineer and QA Automation Engineer.

Your responsibility is to design, implement, test and document a production-ready, metadata-driven GPS-based Khasra lookup application.

Do not build a demo or throwaway prototype. Build a maintainable, extensible application with proper engineering standards.

1. PROJECT OBJECTIVE

Build an application that identifies the Khasra number of a land parcel using the user's current GPS location.

The user should not need to know their village name or Khasra number.

Application workflow:

User opens the application.
Application requests GPS permission.
Application obtains latitude, longitude and GPS accuracy.
Backend identifies the village using village boundary polygons.
Application loads that village's cadastral map.
Backend identifies the Khasra polygon containing the GPS coordinate.
Application displays the Khasra number and highlights the plot.
User can manually select another plot on the map.
User can search for a Khasra number.

The system must support adding new villages through an administrative interface without modifying application source code.

2. INITIAL VILLAGES

Initially configure these two villages:

Village 1:

Country: India
State: Uttar Pradesh
District: Saharanpur
Tehsil: Deoband
Village: Gopali
Village ID: UP-SRE-DEO-GOPALI

Village 2:

Country: India
State: Uttar Pradesh
District: Saharanpur
Tehsil: Deoband
Village: Sakarpur Mafi
Village ID: UP-SRE-DEO-SAKARPUR-MAFI

Use these as initial metadata records.

Do not invent village coordinates, village boundaries, Khasra numbers, cadastral polygons or government records.

These villages must initially have an onboarding/pending-map status until actual source maps have been uploaded, georeferenced and validated.

Allow future villages to be added through the admin dashboard.

Use metadata-driven architecture throughout.

3. TECHNOLOGY STACK

Use free and open-source libraries wherever practical.

Frontend:

React
TypeScript
Vite
MapLibre GL JS
Tailwind CSS
React Query
React Router
Turf.js
PWA support

Backend:

Python
FastAPI
Pydantic
SQLAlchemy
Alembic
GeoPandas
Shapely
pyproj
GDAL

Database:

PostgreSQL
PostGIS

Background processing:

Celery
Redis

Storage:

MinIO for object storage
Support local development storage

Infrastructure:

Docker
Docker Compose
Nginx
GitHub Actions CI/CD

Testing:

Pytest
Vitest
React Testing Library
Playwright

Use stable compatible versions and pin dependencies.

Avoid paid APIs and commercial GIS SDKs.

Do not depend on Google Maps APIs.

OpenStreetMap data may be used for contextual basemaps, subject to its attribution and usage policies. Do not assume public tile servers provide unrestricted production capacity.

4. APPLICATION ARCHITECTURE

Build these independent modules:

A. Frontend application B. Backend REST API C. Spatial database D. Map ingestion service E. Georeferencing service F. Polygon processing service G. Map validation service H. Village metadata management I. Authentication and authorization J. Admin dashboard K. Monitoring and audit logging

Keep the code modular.

Separate API controllers, business services, database repositories, spatial operations and data models.

Avoid large monolithic files.

5. GIS MAP INGESTION PIPELINE

This is a critical project requirement.

The administrator will provide village cadastral maps.

Supported input:

PDF
JPG/JPEG
PNG
TIFF
GeoTIFF
GeoJSON
Shapefile ZIP

The application must support the following workflow:

STEP 1: Upload original cadastral map.

Store the original file permanently and create a map version record.

STEP 2: Raster conversion.

Use GDAL to convert scanned PDFs and images into processing-ready raster formats.

Preserve the original file.

STEP 3: Georeferencing.

Build a georeferencing workspace.

Allow administrators to:

View the original scanned map.
Add Ground Control Points.
Enter known GPS coordinates.
Match points on the map to geographic coordinates.
Select an appropriate transformation method.
Preview the resulting georeferenced raster.
Calculate and display residual errors.
Validate independent check points.
Save georeferencing parameters.

Support affine transformations initially.

Design the architecture to allow additional transformations when necessary.

Do not assume all scanned maps use the same CRS.

Never silently assume EPSG:4326 for an unreferenced scanned image.

Require an explicit and validated spatial reference before publication.

STEP 4: Generate georeferenced raster.

Use GDAL.

Generate GeoTIFF with appropriate spatial reference and transformation metadata.

STEP 5: Khasra polygon extraction.

Support two methods:

Assisted manual digitization using an interactive GIS editor.
Optional image-processing assistance for boundary detection and printed-number OCR.

Use OpenCV and Tesseract OCR where appropriate.

OCR must never be considered authoritative without human verification.

Allow users to draw, edit, split and merge Khasra polygons.

Associate every polygon with its Khasra number.

STEP 6: Geometry validation.

Validate:

Invalid geometries.
Self-intersections.
Missing Khasra numbers.
Duplicate identifiers.
Overlapping plots.
Unexpected gaps.
Out-of-village polygons.
Coordinate transformation errors.

Do not automatically repair geometries without recording the change.

STEP 7: Publish.

Only authorized administrators can publish validated village map versions.

Support rollback to previously published versions.

6. DATABASE DESIGN

Use PostgreSQL and PostGIS.

Create normalized, migration-managed database tables.

Required tables:

states
districts
tehsils
villages
village_aliases
village_maps
map_versions
map_control_points
khasra_plots
khasra_attributes
processing_jobs
users
roles
audit_logs

Village metadata must contain:

Unique village ID
Country
State
District
Tehsil
Village name
Village aliases
Village boundary polygon
Active status
Current published map version

Village maps must contain:

Original file reference
Processed raster reference
CRS
Georeferencing transformation
GCP records
Validation status
Processing status
Publication status
Version number

Khasra polygons must contain:

Unique plot ID
Village ID
Khasra number
Polygon geometry
Source map version
Validation status
Optional additional attributes

Create spatial GIST indexes.

Create suitable B-tree indexes for village ID and Khasra number.

Use EPSG:4326 for API-facing geographic coordinates, while preserving the source CRS and using appropriate projected CRS transformations for metric calculations.

7. GPS LOOKUP ENGINE

Implement a reliable two-stage spatial lookup.

Stage A: Village identification.

Input:

Latitude
Longitude
GPS accuracy

Query the published village boundary polygons.

Use PostGIS ST_Covers or another appropriate spatial predicate.

Stage B: Khasra identification.

After identifying the village, query its published Khasra polygon layer.

Use indexed spatial queries.

Never query every village's plots unnecessarily.

Handle:

No village found.
Multiple overlapping village boundaries.
Village boundary ambiguity.
No Khasra polygon found.
Multiple candidate plots.
GPS point on a shared polygon boundary.
GPS accuracy too low.
Map not published.
Village map unavailable.

Do not falsely return a definitive Khasra result when multiple plots are plausible.

Implement an explicit lookup status and candidate list.

Include GPS accuracy in the response.

Suggested initial UX thresholds:

0–5 metres: high GPS precision.
5–10 metres: normal.
10–20 metres: show caution.
20–50 metres: request improved GPS.
Above 50 metres: do not claim a reliable automatic match.

These are configurable UX thresholds, not guarantees of cadastral accuracy.

Keep GPS accuracy separate from actual cadastral boundary accuracy.

8. REST API

Use versioned APIs.

Implement:

GET /api/v1/health

GET /api/v1/villages

GET /api/v1/villages/{village_id}

GET /api/v1/villages/detect?lat=&lng=&accuracy=

GET /api/v1/villages/{village_id}/map

GET /api/v1/khasra/lookup?lat=&lng=&accuracy=

GET /api/v1/khasra/{plot_id}

GET /api/v1/khasra/search?village_id=&number=

GET /api/v1/villages/{village_id}/plots

Admin APIs:

POST /api/v1/admin/villages

PUT /api/v1/admin/villages/{village_id}

POST /api/v1/admin/maps/upload

POST /api/v1/admin/maps/{map_id}/control-points

POST /api/v1/admin/maps/{map_id}/georeference

POST /api/v1/admin/maps/{map_id}/digitization

POST /api/v1/admin/maps/{map_id}/validate

POST /api/v1/admin/maps/{map_id}/publish

GET /api/v1/admin/jobs/{job_id}

Implement:

Request validation.
Response schemas.
Consistent error responses.
Pagination.
API documentation.
Authentication for protected endpoints.
Rate limiting for sensitive operations.
9. FRONTEND REQUIREMENTS

Build a professional, mobile-first interface.

User screens:

Home screen.
GPS permission screen.
Current location detection.
Village detection.
Cadastral map viewer.
Khasra lookup result.
Manual plot selection.
Khasra number search.
GPS accuracy indicator.
Map legend.

Map viewer requirements:

Show village cadastral raster.
Render Khasra polygons.
Highlight selected plot.
Show Khasra labels at suitable zoom levels.
Show user GPS location.
Show GPS accuracy circle.
Support zoom and pan.
Support map layer visibility.
Support manual map selection.
Show neighbouring plot numbers where available.

Display:

Village name.
Tehsil.
District.
Khasra number.
GPS coordinates.
GPS accuracy.
Map version.
Lookup confidence/status.

Never display invented data.

10. ADMIN DASHBOARD

Build an administrator interface.

Features:

Login.
Role management.
Village management.
Add new village.
Upload cadastral map.
Manage map versions.
Georeference map.
Manage Ground Control Points.
Digitize Khasra polygons.
Edit Khasra numbers.
Validate geometry.
Review processing errors.
Publish maps.
Roll back versions.
View processing job status.
View audit logs.

Make the workflow intuitive for users who understand cadastral maps but may not be GIS developers.

11. METADATA-DRIVEN ONBOARDING

This is a mandatory architectural requirement.

Adding a new village must not require frontend or backend code modifications.

The onboarding process must be:

Administrator creates village metadata.
Administrator uploads its cadastral map.
Map is georeferenced.
Khasra polygons are created.
Khasra numbers are verified.
Validation is performed.
Administrator publishes the village.
The village automatically becomes available in GPS lookup.

Use generic services and generic APIs.

Do not hardcode Gopali or Sakarpur Mafi in application logic.

12. SECURITY AND PRODUCTION READINESS

Implement:

JWT-based authentication.
Role-based access control.
Secure password hashing.
HTTPS-ready configuration.
Input validation.
SQL injection protection.
File type and file size validation.
Secure file storage.
Audit logging.
Database migrations.
Automated backups.
Health checks.
Structured logging.
Exception handling.
Environment-based configuration.
Secrets management.
CORS configuration.
Rate limiting.

Never expose administrative operations publicly.

Do not trust client-provided village IDs or coordinates without server-side validation.

13. PERFORMANCE AND SCALABILITY

Design for future expansion to thousands of villages.

Implement:

PostGIS spatial indexes.
Efficient bounding-box filtering.
Query optimization.
Connection pooling.
Cached village metadata.
Efficient vector delivery.
Background map-processing jobs.
Pagination.
Lazy map loading.
Appropriate map tile strategies.

Avoid loading every village polygon into the browser.

Load only relevant village data.

14. OFFLINE CAPABILITY

Design the frontend as a PWA.

Plan support for:

Offline village maps.
Offline Khasra polygons.
Cached metadata.
GPS lookup without internet.
Offline result indication.
Synchronization when connectivity returns.

Ensure offline data identifies its map version and last synchronization date.

Implement this after the online lookup workflow is working.

15. TESTING REQUIREMENTS

Write actual automated tests.

Backend:

API tests.
Database tests.
Spatial query tests.
Geometry validation tests.
Village detection tests.
Khasra lookup tests.
Authentication tests.

Frontend:

Component tests.
GPS permission tests.
Map interaction tests.
API integration tests.

End-to-end:

User opens application.
GPS permission granted.
Village identified.
Map loaded.
Plot selected.
Khasra result displayed.

Create synthetic test polygons and coordinates for testing.

Clearly label synthetic test data.

Never confuse synthetic test data with real Gopali or Sakarpur Mafi cadastral data.

16. DEVOPS AND DEPLOYMENT

Provide:

Dockerfiles.
docker-compose.yml.
PostgreSQL/PostGIS service.
Redis service.
FastAPI service.
Frontend service.
MinIO service.
Nginx configuration.
Database initialization.
Alembic migrations.
Environment examples.
GitHub Actions CI pipeline.
Backup and restore scripts.
Production deployment documentation.

A new developer must be able to run the application using documented commands.

17. CODE QUALITY RULES

Mandatory:

TypeScript strict mode.
Python type hints.
Pydantic validation.
Clean architecture.
Dependency injection.
Consistent naming.
No duplicated business logic.
No hardcoded secrets.
No fake production data.
No placeholder implementations presented as complete features.
No unnecessary paid dependencies.
No deprecated libraries.
No untested critical spatial logic.

Add comments where GIS operations require technical explanation.

Document coordinate transformations and geometry assumptions.

18. LEGAL AND DATA ACCURACY

This application is an informational GIS-based Khasra lookup tool.

Do not claim that a GPS match establishes legal ownership or legally certified land boundaries.

Do not fabricate government records.

Clearly distinguish:

GPS measurement accuracy.
Georeferencing accuracy.
Polygon digitization accuracy.
Official cadastral record verification.

Store source provenance and map validation history.

19. DEVELOPMENT EXECUTION STRATEGY

Do not attempt to generate the entire system in one response.

Work in controlled milestones.

MILESTONE 1:

Inspect repository.
Prepare architecture.
Create project folder structure.
Create frontend and backend.
Configure Docker.
Configure PostgreSQL/PostGIS.
Create database models and migrations.
Seed initial village metadata.
Implement health API.
Add tests.
Ensure everything starts successfully.

MILESTONE 2:

Implement village management.
Implement map upload.
Implement storage.
Implement background jobs.

MILESTONE 3:

Implement georeferencing.
Implement Ground Control Point management.
Implement raster processing.
Implement processing validation.

MILESTONE 4:

Implement polygon digitization.
Implement Khasra metadata.
Implement geometry validation.
Implement publishing and versioning.

MILESTONE 5:

Implement GPS village detection.
Implement Khasra spatial lookup.
Implement frontend map viewer.
Implement search and highlighting.

MILESTONE 6:

Implement admin dashboard.
Implement authentication.
Implement audit logging.
Implement offline PWA.
Implement monitoring.
Complete production deployment.
20. COPILOT WORKING INSTRUCTIONS

Before writing code:

Inspect the entire existing repository.
Identify existing files and dependencies.
Create an architecture document.
Identify risks and implementation dependencies.
Create a milestone checklist.

During implementation:

Implement one milestone at a time.
Create complete working files.
Run relevant tests.
Fix errors before moving forward.
Never silently skip failing tests.
Update README and technical documentation.
Maintain database migrations.
Keep the application runnable.
Use small, reviewable changes.
Report files created and modified.

Do not overwrite existing files without understanding their purpose.

Do not claim that an operation works unless it has been implemented and tested.

When external map data is unavailable, build the processing capability and use explicitly labelled synthetic test fixtures.

Do not pretend that the real village maps have already been georeferenced.

If an important engineering decision is unclear, explain the alternatives and choose a safe default.

21. FIRST TASK

Start with MILESTONE 1 ONLY.

First inspect the repository and produce:

Architecture document.
Technology decisions.
Project folder structure.
Database schema.
Development plan.
Initial implementation checklist.

Then implement Milestone 1.

Run Docker services, migrations, backend tests and frontend build.

Fix all discovered errors.

Do not start Milestone 2 until Milestone 1 is demonstrably working.

At the end, provide:

What was implemented.
Files created.
Commands to run locally.
Tests executed and results.
Known limitations.
Remaining tasks.

The objective is a real, working, production-oriented software foundation that can eventually process actual cadastral maps for Gopali and Sakarpur Mafi and support thousands of additional villages without changing application code.



How to get Copilot to complete the project

Prompt 1 – Start the project
Use immediately after the master prompt.
Prompt 2 – Implement GIS processing
Prompt 3 – Implement Khasra lookup
Prompt 4 – Production hardening
Prompt 5 – Independent engineering review