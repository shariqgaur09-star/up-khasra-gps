"""Background processing of uploaded map versions (pipeline STEP 2).

Raster sources (PDF/JPEG/PNG/TIFF) are converted to a tiled GeoTIFF plus a PNG
preview. Vector sources (GeoJSON/Shapefile) are inspected and summarised; turning
them into Khasra plots is a separate, human-verified step (Milestone 4).

No CRS is ever assigned here. An embedded CRS (GeoTIFF/GeoPDF/.prj/GeoJSON) is
recorded in ``source_metadata.embedded_crs`` as evidence only; ``source_crs``
stays NULL until an administrator confirms it during georeferencing.
"""

import json
import tempfile
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import shapely
import structlog
from geoalchemy2.shape import from_shape
from pyproj import Transformer
from shapely.geometry import MultiPolygon, shape
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.enums import (
    DigitizationMethod,
    JobStatus,
    JobType,
    OnboardingStatus,
    PlotValidationStatus,
    ProcessingStatus,
    PublicationStatus,
    SourceFormat,
    ValidationStatus,
)
from app.models.khasra import KhasraAttribute, KhasraPlot
from app.repositories.map_repository import JobRepository, MapRepository
from app.repositories.plot_repository import PlotRepository
from app.services.map_service import derived_key
from app.services.storage import ObjectStorage
from app.spatial.extraction import (
    ExtractionError,
    ExtractionParams,
    extract_plots,
    read_numbers,
    read_pnm,
    tesseract_available,
)
from app.spatial.gdal import GdalError, GdalTools, summarise_crs
from app.spatial.geometry import (
    UNLABELLED_PREFIX,
    GeometryError,
    geodesic_area_sq_m,
    normalize_khasra_number,
    to_multipolygon,
)

logger = structlog.get_logger(__name__)

SessionScope = Callable[[], AbstractContextManager[Session]]


@dataclass(frozen=True)
class _Claim:
    version_id: uuid.UUID
    sheet_id: uuid.UUID
    village_code: str
    original_key: str
    source_format: SourceFormat
    job_type: JobType
    processed_key: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _Outcome:
    metadata: dict[str, Any]
    processed_key: str | None
    preview_key: str | None
    result: dict[str, Any]


@dataclass(frozen=True)
class _ImportOutcome:
    plots: list[tuple[str, MultiPolygon]]
    skipped: list[dict[str, Any]]
    source_crs: str
    # Automatic extraction only: per-plot method and OCR evidence, extra job result.
    methods: list[DigitizationMethod] | None = None
    ocr: list[dict[str, Any] | None] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _GeorefOutcome:
    georeferenced_key: str
    output: dict[str, Any]


# Jobs that work on an already converted source; failure leaves the source usable.
_DERIVED_JOBS = {JobType.GEOREFERENCE, JobType.PLOT_IMPORT, JobType.PLOT_EXTRACTION}


class ProcessingError(Exception):
    """Expected failure with a message safe to show administrators."""


class MapProcessingService:
    def __init__(
        self,
        session_scope: SessionScope,
        storage: ObjectStorage,
        settings: Settings,
        gdal: GdalTools | None = None,
    ) -> None:
        self._scope = session_scope
        self._storage = storage
        self._settings = settings
        self._gdal = gdal or GdalTools(settings.gdal_timeout_s, settings.pdf_render_dpi)

    def run(self, job_id: uuid.UUID, *, redelivered: bool = False) -> JobStatus | None:
        with self._scope() as s:
            job = JobRepository(s).get(job_id)
            sync_job = job is not None and job.job_type is JobType.BHUNAKSHA_SYNC
        if sync_job:
            from app.services.bhunaksha_sync import SyncJobRunner

            return SyncJobRunner(self._scope, self._storage).run(job_id, redelivered=redelivered)
        claim = self._claim(job_id, redelivered)
        if claim is None:
            return None
        version_id, fmt = claim.version_id, claim.source_format
        log = logger.bind(
            job_id=str(job_id), map_version_id=str(version_id), job_type=claim.job_type.value
        )
        log.info("map_processing_started", source_format=fmt.value)
        outcome: _Outcome | _GeorefOutcome | _ImportOutcome
        try:
            with tempfile.TemporaryDirectory(prefix="mapjob-") as tmp:
                workdir = Path(tmp)
                if claim.job_type is JobType.GEOREFERENCE:
                    outcome = self._georeference(workdir, claim)
                elif claim.job_type is JobType.PLOT_IMPORT:
                    outcome = self._import_plots(workdir, claim)
                elif claim.job_type is JobType.PLOT_EXTRACTION:
                    outcome = self._extract_plots(workdir, claim)
                else:
                    src = workdir / f"original{_suffix(fmt)}"
                    self._storage.download_to(claim.original_key, src)
                    if fmt.is_raster:
                        outcome = self._process_raster(src, workdir, claim)
                    else:
                        outcome = self._inspect_vector(src, claim)
        except (ProcessingError, GdalError) as exc:
            log.warning("map_processing_failed", error=str(exc))
            self._finish_failed(job_id, version_id, str(exc), claim.job_type)
            return JobStatus.FAILED
        except Exception:
            log.exception("map_processing_crashed")
            self._finish_failed(
                job_id, version_id, "Internal processing error; see server logs", claim.job_type
            )
            raise
        if isinstance(outcome, _GeorefOutcome):
            self._finish_georef_ok(job_id, version_id, outcome)
        elif isinstance(outcome, _ImportOutcome):
            try:
                self._finish_import_ok(job_id, version_id, outcome, claim.params)
            except ProcessingError as exc:
                self._finish_failed(job_id, version_id, str(exc), claim.job_type)
                return JobStatus.FAILED
        else:
            self._finish_ok(job_id, version_id, outcome)
        log.info("map_processing_succeeded")
        return JobStatus.SUCCEEDED

    # ---- state transitions (short transactions; GDAL work happens outside them) ----
    def _claim(self, job_id: uuid.UUID, redelivered: bool) -> _Claim | None:
        with self._scope() as s:
            job = JobRepository(s).get(job_id, for_update=True)
            if job is None:
                logger.error("job_not_found", job_id=str(job_id))
                return None
            runnable = {JobStatus.QUEUED} | ({JobStatus.RUNNING} if redelivered else set())
            if job.status not in runnable or job.map_version_id is None:
                logger.info("job_not_runnable", job_id=str(job_id), status=job.status.value)
                return None
            version = MapRepository(s).get_version(job.map_version_id, for_update=True)
            if version is None:
                job.status = JobStatus.FAILED
                job.error_message = "Map version no longer exists"
                return None
            job.status = JobStatus.RUNNING
            job.started_at = datetime.now(UTC)
            job.progress = 5
            if job.job_type not in _DERIVED_JOBS:
                version.processing_status = ProcessingStatus.CONVERTING
            return _Claim(
                version_id=version.id,
                sheet_id=version.village_map_id,
                village_code=version.village_map.village.village_code,
                original_key=version.original_file_key,
                source_format=version.source_format,
                job_type=job.job_type,
                processed_key=version.processed_raster_key,
                params=dict(job.params or {}),
                metadata=dict(version.source_metadata or {}),
            )

    def _finish_ok(self, job_id: uuid.UUID, version_id: uuid.UUID, outcome: _Outcome) -> None:
        with self._scope() as s:
            job = _require(JobRepository(s).get(job_id, for_update=True))
            version = _require(MapRepository(s).get_version(version_id, for_update=True))
            version.source_metadata = outcome.metadata
            version.processed_raster_key = outcome.processed_key
            version.preview_key = outcome.preview_key
            version.processing_status = ProcessingStatus.CONVERTED
            job.status = JobStatus.SUCCEEDED
            job.progress = 100
            job.result = outcome.result
            job.error_message = None
            job.finished_at = datetime.now(UTC)

    def _finish_georef_ok(
        self, job_id: uuid.UUID, version_id: uuid.UUID, outcome: _GeorefOutcome
    ) -> None:
        with self._scope() as s:
            job = _require(JobRepository(s).get(job_id, for_update=True))
            version = _require(MapRepository(s).get_version(version_id, for_update=True))
            params = dict(version.transformation_params or {})
            requested = job.params or {}
            if params.get("geotransform") != requested.get(
                "geotransform"
            ) or version.source_crs != requested.get("target_crs"):
                # Control points were changed/re-saved while this job ran: result is stale.
                job.status = JobStatus.CANCELLED
                job.error_message = "Georeferencing changed while the job was running"
                job.finished_at = datetime.now(UTC)
                return
            version.georeferenced_raster_key = outcome.georeferenced_key
            version.transformation_params = params | {"output": outcome.output}
            version.processing_status = ProcessingStatus.GEOREFERENCED
            job.status = JobStatus.SUCCEEDED
            job.progress = 100
            job.result = outcome.output
            job.error_message = None
            job.finished_at = datetime.now(UTC)

    def _finish_import_ok(
        self,
        job_id: uuid.UUID,
        version_id: uuid.UUID,
        outcome: _ImportOutcome,
        params: dict[str, Any],
    ) -> None:
        with self._scope() as s:
            job = _require(JobRepository(s).get(job_id, for_update=True))
            version = _require(MapRepository(s).get_version(version_id, for_update=True))
            if version.publication_status is not PublicationStatus.DRAFT:
                raise ProcessingError("Map version is no longer a draft")
            extracted = outcome.methods is not None
            if extracted and (
                version.source_crs != params.get("target_crs")
                or (version.transformation_params or {}).get("geotransform")
                != params.get("geotransform")
            ):
                raise ProcessingError("Georeferencing changed while plots were being extracted")
            plots = PlotRepository(s)
            existing = plots.count_for_version(version.id)
            if existing and not params.get("replace_existing"):
                raise ProcessingError(f"Map version already has {existing} plots")
            plots.delete_for_version(version.id)
            village = version.village_map.village
            for index, (number, geom) in enumerate(outcome.plots):
                plot = KhasraPlot(
                    village_id=village.id,
                    map_version_id=version.id,
                    khasra_number=number,
                    khasra_number_normalized=normalize_khasra_number(number),
                    geometry=from_shape(geom, srid=4326),
                    area_sq_m=geodesic_area_sq_m(geom),
                    digitization_method=(
                        outcome.methods[index] if outcome.methods else DigitizationMethod.IMPORTED
                    ),
                    validation_status=PlotValidationStatus.UNVERIFIED,
                )
                evidence = outcome.ocr[index] if outcome.ocr else None
                if evidence:
                    plot.attributes.append(
                        KhasraAttribute(key="ocr", value=evidence, source="ocr:tesseract")
                    )
                plots.add(plot)
            if not extracted:
                # Raster versions stay "georeferenced" so plots remain editable.
                version.source_crs = outcome.source_crs
                version.processing_status = ProcessingStatus.DIGITIZED
            version.validation_status = ValidationStatus.NOT_VALIDATED
            version.validation_report = None
            if village.onboarding_status in {
                OnboardingStatus.PENDING_MAP,
                OnboardingStatus.MAP_UPLOADED,
            }:
                village.onboarding_status = OnboardingStatus.DIGITIZING
            job.status = JobStatus.SUCCEEDED
            job.progress = 100
            job.result = {
                "imported": len(outcome.plots),
                "replaced": existing,
                "skipped": outcome.skipped[:500],
                "skipped_count": len(outcome.skipped),
                "note": "Imported plots are unverified until reviewed against the source map.",
            } | outcome.extra
            job.error_message = None
            job.finished_at = datetime.now(UTC)

    def _finish_failed(
        self, job_id: uuid.UUID, version_id: uuid.UUID, message: str, job_type: JobType
    ) -> None:
        with self._scope() as s:
            job = _require(JobRepository(s).get(job_id, for_update=True))
            version = _require(MapRepository(s).get_version(version_id, for_update=True))
            # Failed georeference/import jobs leave the converted source usable.
            if job_type not in _DERIVED_JOBS:
                version.processing_status = ProcessingStatus.FAILED
            job.status = JobStatus.FAILED
            job.error_message = message[:2000]
            job.finished_at = datetime.now(UTC)

    # ---- work ----
    def _process_raster(self, src: Path, workdir: Path, claim: _Claim) -> _Outcome:
        fmt = claim.source_format
        source = str(src)
        meta: dict[str, Any] = {"kind": "raster"}
        warnings: list[str] = []
        if fmt is SourceFormat.PDF:
            pages = self._gdal.pdf_page_count(source)
            meta["pdf_pages"] = pages
            meta["pdf_render_dpi"] = self._settings.pdf_render_dpi
            if pages > 1:
                warnings.append(f"PDF has {pages} pages; only page 1 was converted")
                source = f"PDF:1:{src}"

        info = self._gdal.raster_info(source, fmt)
        width, height = info["size"]
        if width * height > self._settings.max_raster_pixels:
            raise ProcessingError(
                f"Raster is {width}x{height} pixels, above the limit of "
                f"{self._settings.max_raster_pixels} pixels"
            )
        meta.update(_raster_facts(info))
        if meta["embedded_crs"] is None:
            warnings.append(
                "No embedded coordinate reference system: the map must be georeferenced "
                "with ground control points before use"
            )

        processed = workdir / "processed.tif"
        self._gdal.to_geotiff(source, processed, fmt)
        processed_info = self._gdal.raster_info(str(processed), SourceFormat.TIFF)
        preview = workdir / "preview.png"
        self._gdal.make_preview(
            processed, preview, processed_info, self._settings.preview_max_size_px
        )

        processed_key = derived_key(
            claim.village_code, claim.sheet_id, claim.version_id, "processed.tif"
        )
        preview_key = derived_key(
            claim.village_code, claim.sheet_id, claim.version_id, "preview.png"
        )
        self._storage.put_file(processed_key, processed, "image/tiff")
        self._storage.put_file(preview_key, preview, "image/png")

        meta["warnings"] = warnings
        return _Outcome(
            metadata=meta,
            processed_key=processed_key,
            preview_key=preview_key,
            result={"width": width, "height": height, "warnings": warnings},
        )

    def _georeference(self, workdir: Path, claim: _Claim) -> _GeorefOutcome:
        """Attach the fitted transformation and CRS to the processed raster.

        ``-a_gt`` writes the affine geotransform exactly — no resampling, so the
        original pixels are preserved. Reprojection/tiling for display happens later.
        """
        target = claim.params.get("target_crs")
        gt = claim.params.get("geotransform")
        if not claim.processed_key or not target or not gt or len(gt) != 6:
            raise ProcessingError("Georeference job is missing its processed raster or parameters")
        src = workdir / "processed.tif"
        self._storage.download_to(claim.processed_key, src)
        out = workdir / "georeferenced.tif"
        self._gdal.assign_georeferencing(src, out, target, [float(v) for v in gt])
        info = self._gdal.raster_info(str(out), SourceFormat.TIFF)
        width, height = info["size"]
        # Footprint computed at full precision from the geotransform (gdalinfo's
        # wgs84Extent is rounded to ~1 cm, which matters along long sheet edges).
        to_ll = Transformer.from_crs(target, "EPSG:4326", always_xy=True)
        coords = []
        for px, py in ((0, 0), (width, 0), (width, height), (0, height), (0, 0)):
            x = gt[0] + gt[1] * px + gt[2] * py
            y = gt[3] + gt[4] * px + gt[5] * py
            coords.append(list(to_ll.transform(x, y)))
        extent = {"type": "Polygon", "coordinates": [coords]}
        lons = [c[0] for c in coords]
        lats = [c[1] for c in coords]
        key = derived_key(claim.village_code, claim.sheet_id, claim.version_id, "georeferenced.tif")
        self._storage.put_file(key, out, "image/tiff")
        return _GeorefOutcome(
            georeferenced_key=key,
            output={
                "crs": target,
                "wgs84_footprint": extent,
                "wgs84_bbox": [min(lons), min(lats), max(lons), max(lats)],
            },
        )

    def _import_plots(self, workdir: Path, claim: _Claim) -> _ImportOutcome:
        fmt = claim.source_format
        field_name = str(claim.params.get("khasra_field") or "")
        source_crs = str(claim.params.get("source_crs") or "")
        if not field_name or not source_crs:
            raise ProcessingError("Import job is missing khasra_field or source_crs")
        src = workdir / f"original{_suffix(fmt)}"
        self._storage.download_to(claim.original_key, src)
        path = str(src)
        if fmt is SourceFormat.SHAPEFILE_ZIP:
            member = (claim.metadata.get("zip") or {}).get("shapefile_member")
            if not member:
                raise ProcessingError("Shapefile member not recorded at upload")
            path = f"/vsizip/{src}/{member}"
        out = workdir / "plots.geojson"
        self._gdal.vector_to_geojson(path, fmt, out, source_crs, field_name)
        features = json.loads(out.read_text("utf-8")).get("features", [])
        if len(features) > self._settings.max_import_features:
            raise ProcessingError(
                f"{len(features)} features exceeds the import limit of "
                f"{self._settings.max_import_features}"
            )
        plots: list[tuple[str, MultiPolygon]] = []
        skipped: list[dict[str, Any]] = []
        for index, feature in enumerate(features):
            raw = (feature.get("properties") or {}).get(field_name)
            number = " ".join(str(raw).split()) if raw is not None else ""
            if not number or len(number) > 64:
                skipped.append({"index": index, "reason": "missing or over-long Khasra number"})
                continue
            geometry = feature.get("geometry")
            if not geometry:
                skipped.append({"index": index, "khasra_number": number, "reason": "no geometry"})
                continue
            try:
                # Invalid geometries are imported unchanged; validation reports them.
                geom = to_multipolygon(shape(geometry))
            except (GeometryError, ValueError, TypeError) as exc:
                skipped.append({"index": index, "khasra_number": number, "reason": str(exc)})
                continue
            plots.append((number, geom))
        if not plots:
            raise ProcessingError("No importable polygon features with a Khasra number were found")
        return _ImportOutcome(plots=plots, skipped=skipped, source_crs=source_crs)

    def _extract_plots(self, workdir: Path, claim: _Claim) -> _ImportOutcome:
        """Detect plot outlines in the georeferenced raster (draft, human-verified)."""
        target = claim.params.get("target_crs")
        gt = claim.params.get("geotransform")
        if not claim.processed_key or not target or not gt or len(gt) != 6:
            raise ProcessingError("Extraction needs a georeferenced map version")
        src = workdir / "processed.tif"
        self._storage.download_to(claim.processed_key, src)
        image = workdir / "image.ppm"
        self._gdal.to_pnm(src, image)
        rgb = read_pnm(image)
        threshold = claim.params.get("line_threshold")
        params = ExtractionParams(
            line_threshold=int(threshold) if threshold is not None else None,
            min_area_px=int(claim.params.get("min_area_px") or ExtractionParams.min_area_px),
        )
        try:
            result = extract_plots(rgb, params)
        except ExtractionError as exc:
            raise ProcessingError(str(exc)) from exc
        if len(result.plots) > self._settings.max_import_features:
            raise ProcessingError(
                f"{len(result.plots)} regions exceeds the limit of "
                f"{self._settings.max_import_features}; check the line threshold"
            )
        readings = {}
        ocr_status = "not requested"
        if claim.params.get("ocr", True):
            binary = self._settings.tesseract_binary
            if not tesseract_available(binary):
                ocr_status = "unavailable (Tesseract is not installed on the worker)"
            else:
                try:
                    readings = read_numbers(
                        rgb, result, workdir, binary=binary, timeout_s=self._settings.gdal_timeout_s
                    )
                    ocr_status = "done"
                except ExtractionError as exc:
                    ocr_status = f"failed: {exc}"

        to_ll = Transformer.from_crs(target, "EPSG:4326", always_xy=True)
        a = [float(v) for v in gt]

        def pixel_to_lonlat(coords: np.ndarray) -> np.ndarray:
            px, py = coords[:, 0], coords[:, 1]
            lon, lat = to_ll.transform(a[0] + a[1] * px + a[2] * py, a[3] + a[4] * px + a[5] * py)
            return np.column_stack([lon, lat])

        # Number unread plots in reading order (top-to-bottom, left-to-right).
        ordered = sorted(
            result.plots,
            key=lambda p: (round(p.polygon.centroid.y / 20), p.polygon.centroid.x),
        )
        plots: list[tuple[str, MultiPolygon]] = []
        methods: list[DigitizationMethod] = []
        ocr: list[dict[str, Any] | None] = []
        skipped: list[dict[str, Any]] = []
        unlabelled = 0
        for item in ordered:
            try:
                geom = to_multipolygon(shapely.transform(item.polygon, pixel_to_lonlat))
            except GeometryError as exc:
                skipped.append({"region": item.label, "reason": str(exc)})
                continue
            reading = readings.get(item.label)
            evidence = (
                {
                    "text": reading.text,
                    "confidence": reading.confidence,
                    "alternatives": reading.alternatives,
                }
                if reading is not None
                else None
            )
            ocr.append(evidence)
            if reading is not None and reading.confidence >= self._settings.ocr_min_confidence:
                plots.append((reading.text, geom))
                methods.append(DigitizationMethod.OCR_ASSISTED)
            else:
                # Low-confidence readings stay as a hint in the "ocr" attribute.
                unlabelled += 1
                plots.append((f"{UNLABELLED_PREFIX}{unlabelled:04d}", geom))
                methods.append(DigitizationMethod.AUTO_EXTRACTED)
        if not plots:
            raise ProcessingError("No plots could be extracted from this map")
        return _ImportOutcome(
            plots=plots,
            skipped=skipped,
            source_crs=str(target),
            methods=methods,
            ocr=ocr,
            extra={
                "method": "automatic extraction",
                "line_threshold": result.threshold,
                "ocr": ocr_status,
                "ocr_numbered": len(plots) - unlabelled,
                "ocr_min_confidence": self._settings.ocr_min_confidence,
                "unlabelled": unlabelled,
                "note": "Extracted plots are drafts: check every outline and number against "
                "the source map. UNLABELLED-* plots must be numbered before publication.",
            },
        )

    def _inspect_vector(self, src: Path, claim: _Claim) -> _Outcome:
        fmt = claim.source_format
        existing_meta = claim.metadata
        path = str(src)
        meta: dict[str, Any] = {"kind": "vector", **existing_meta}
        warnings: list[str] = list((existing_meta.get("zip") or {}).get("warnings", []))
        if fmt is SourceFormat.SHAPEFILE_ZIP:
            member = (existing_meta.get("zip") or {}).get("shapefile_member")
            if not member:
                raise ProcessingError("Shapefile member not recorded at upload")
            path = f"/vsizip/{src}/{member}"

        info = self._gdal.vector_info(path, fmt)
        layers = []
        for layer in info.get("layers", []):
            geom_fields = layer.get("geometryFields") or [{}]
            geom = geom_fields[0]
            layers.append(
                {
                    "name": layer.get("name"),
                    "feature_count": layer.get("featureCount"),
                    "geometry_type": geom.get("type"),
                    "embedded_crs": summarise_crs(geom.get("coordinateSystem")),
                    "extent": geom.get("extent"),
                    "fields": [f.get("name") for f in layer.get("fields", [])],
                }
            )
        if not layers:
            raise ProcessingError("No vector layers found in the file")
        for lyr in layers:
            if not lyr["feature_count"]:
                warnings.append(f"Layer {lyr['name']!r} has no features")
            if lyr["geometry_type"] not in {
                "Polygon",
                "MultiPolygon",
                "Polygon25D",
                "MultiPolygon25D",
            }:
                warnings.append(
                    f"Layer {lyr['name']!r} geometry type is {lyr['geometry_type']}, not polygons"
                )
            if lyr["embedded_crs"] is None:
                warnings.append(f"Layer {lyr['name']!r} has no coordinate reference system")
        meta["layers"] = layers
        meta["warnings"] = warnings
        return _Outcome(
            metadata=meta,
            processed_key=None,
            preview_key=None,
            result={"layers": len(layers), "warnings": warnings},
        )


def _raster_facts(info: dict[str, Any]) -> dict[str, Any]:
    stac = info.get("stac") or {}
    gt = info.get("geoTransform")
    return {
        "driver": info.get("driverShortName"),
        "width": info["size"][0],
        "height": info["size"][1],
        "band_count": len(info.get("bands", [])),
        "band_types": [b.get("type") for b in info.get("bands", [])],
        "embedded_crs": summarise_crs(info.get("coordinateSystem"), stac.get("proj:epsg")),
        "embedded_geotransform": gt,
        "embedded_gcp_count": len((info.get("gcps") or {}).get("gcpList", [])),
    }


def _suffix(fmt: SourceFormat) -> str:
    return {
        SourceFormat.PDF: ".pdf",
        SourceFormat.JPEG: ".jpg",
        SourceFormat.PNG: ".png",
        SourceFormat.TIFF: ".tif",
        SourceFormat.GEOJSON: ".geojson",
        SourceFormat.SHAPEFILE_ZIP: ".zip",
    }[fmt]


def _require[T](obj: T | None) -> T:
    if obj is None:
        raise RuntimeError("Row disappeared during processing")
    return obj
