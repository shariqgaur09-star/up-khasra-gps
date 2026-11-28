Repository Instructions – UP Khasra GPS
Always follow the master project architecture and milestone plan.
Use metadata-driven village configuration.
Never hardcode village-specific application logic.
Use PostgreSQL and PostGIS for spatial operations.
Preserve source coordinate reference systems.
Never assume an unreferenced scanned map is EPSG:4326.
Never fabricate actual village boundaries, GPS coordinates or Khasra records.
Use synthetic data only for clearly labelled tests.
Keep georeferencing, digitization and validation as separate services.
Require human verification before publishing extracted Khasra polygons.
Use proper database migrations.
Add automated tests for every critical feature.
Run tests and builds after code changes.
Keep frontend and backend independently maintainable.
Use strict TypeScript and Python type hints.
Never commit secrets or credentials.
Document all APIs and GIS assumptions.
Do not mark unfinished functionality as complete.
Keep README and milestone documentation updated.
Prefer free and open-source dependencies.
Maintain backward compatibility where practical.
Never claim that a GPS lookup establishes legal land ownership or certified boundaries.