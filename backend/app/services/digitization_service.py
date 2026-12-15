"""Khasra plot digitization (pipeline STEP 5).

Plots belong to one draft map version. Any change to a plot resets it to
``unverified`` and resets the version's validation, so publication always requires a
fresh validation and human verification of every plot. Automatic extraction (import or
OCR) is never authoritative on its own.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import LineString, MultiPolygon, shape
from shapely.ops import split, unary_union
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ForbiddenError, InvalidStateError, NotFoundError, UnprocessableError
from app.models.enums import (
    DigitizationMethod,
    JobType,
    OnboardingStatus,
    PlotValidationStatus,
    ProcessingStatus,
    PublicationStatus,
    ValidationStatus,
)
from app.models.geography import API_SRID
from app.models.khasra import KhasraAttribute, KhasraPlot
from app.models.maps import MapVersion
from app.models.system import AuditLog, ProcessingJob
from app.repositories.map_repository import JobRepository, MapRepository
from app.repositories.plot_repository import PlotRepository
from app.schemas.plots import (
    NumberingResult,
    NumberingSummary,
    NumberingTask,
    PlotChangeResult,
    PlotCreate,
    PlotExtract,
    PlotFeature,
    PlotFeatureCollection,
    PlotImport,
    PlotMerge,
    PlotProperties,
    PlotSplit,
    PlotUpdate,
)
from app.services.audit_service import AuditService, RequestContext
from app.services.job_service import JobDispatcher, JobService
from app.spatial.crs import CrsValidationError, normalise_epsg
from app.spatial.geometry import (
    UNLABELLED_PREFIX,
    GeometryError,
    clean_khasra_number,
    geodesic_area_sq_m,
    normalize_khasra_number,
    parse_plot_geometry,
    to_geojson,
    to_multipolygon,
)

logger = structlog.get_logger(__name__)

_EDIT_ACTIONS = {"plot.create", "plot.update", "plot.merge", "plot.split_part"}


def plot_feature(plot: KhasraPlot) -> PlotFeature:
    return PlotFeature(
        id=plot.id,
        geometry=to_geojson(to_shape(plot.geometry)),
        properties=PlotProperties(
            plot_id=plot.id,
            khasra_number=plot.khasra_number,
            area_sq_m=plot.area_sq_m,
            validation_status=plot.validation_status,
            digitization_method=plot.digitization_method,
            verified_at=plot.verified_at,
            updated_at=plot.updated_at,
        ),
    )


def _snapshot(plot: KhasraPlot) -> dict[str, Any]:
    return {
        "khasra_number": plot.khasra_number,
        "geometry": to_geojson(to_shape(plot.geometry)),
        "validation_status": plot.validation_status.value,
    }


class DigitizationService:
    def __init__(self, session: Session, dispatcher: JobDispatcher | None = None) -> None:
        self._s = session
        self._maps = MapRepository(session)
        self._plots = PlotRepository(session)
        self._jobs = JobService(session, dispatcher)
        self._job_repo = JobRepository(session)
        self._audit = AuditService(session)

    # ------------------------------------------------------------------ reads
    def list_plots(self, version_id: uuid.UUID) -> PlotFeatureCollection:
        self._version(version_id)
        return PlotFeatureCollection(
            map_version_id=version_id,
            features=[plot_feature(p) for p in self._plots.list_for_version(version_id)],
        )

    # ------------------------------------------------------------------ edits
    def create(self, version_id: uuid.UUID, body: PlotCreate, ctx: RequestContext) -> PlotFeature:
        version = self._editable(version_id)
        geom, repaired = self._geometry(body.geometry, body.auto_repair)
        plot = self._new_plot(version, body.khasra_number, geom, DigitizationMethod.MANUAL)
        self._touch(version)
        self._audit.record(
            ctx,
            "plot.create",
            "khasra_plot",
            str(plot.id),
            after=_snapshot(plot) | ({"geometry_repaired": repaired} if repaired else {}),
        )
        return plot_feature(plot)

    def update(self, plot_id: uuid.UUID, body: PlotUpdate, ctx: RequestContext) -> PlotFeature:
        plot, version = self._editable_plot(plot_id)
        if body.khasra_number is None and body.geometry is None:
            raise UnprocessableError("Provide khasra_number and/or geometry")
        before = _snapshot(plot)
        repaired = None
        if body.khasra_number is not None:
            number = self._number(body.khasra_number)
            plot.khasra_number = number
            plot.khasra_number_normalized = normalize_khasra_number(number)
        if body.geometry is not None:
            geom, repaired = self._geometry(body.geometry, body.auto_repair)
            plot.geometry = from_shape(geom, srid=API_SRID)
            plot.area_sq_m = geodesic_area_sq_m(geom)
        self._unverify(plot)
        self._touch(version)
        self._s.flush()
        self._audit.record(
            ctx,
            "plot.update",
            "khasra_plot",
            str(plot.id),
            before=before,
            after=_snapshot(plot) | ({"geometry_repaired": repaired} if repaired else {}),
        )
        return plot_feature(plot)

    def delete(self, plot_id: uuid.UUID, ctx: RequestContext) -> None:
        plot, version = self._editable_plot(plot_id)
        before = _snapshot(plot)
        self._plots.delete(plot)
        self._touch(version)
        self._audit.record(ctx, "plot.delete", "khasra_plot", str(plot_id), before=before)

    def split(self, plot_id: uuid.UUID, body: PlotSplit, ctx: RequestContext) -> PlotChangeResult:
        """Split a plot along a line. Every part keeps the original number until an operator
        assigns the new numbers (duplicates are reported by validation, blocking publication)."""
        plot, version = self._editable_plot(plot_id)
        if body.line.get("type") != "LineString":
            raise UnprocessableError("Split line must be a GeoJSON LineString")
        try:
            line = shape(body.line)
        except Exception as exc:
            raise UnprocessableError(f"Malformed split line: {exc}") from exc
        if not isinstance(line, LineString) or line.is_empty:
            raise UnprocessableError("Split line must be a non-empty LineString")
        original = to_shape(plot.geometry)
        number = plot.khasra_number
        parts = [p for p in split(original, line).geoms if p.area > 0]
        if len(parts) < 2:
            raise UnprocessableError("The line does not cut the plot into two or more parts")
        before = _snapshot(plot)
        self._plots.delete(plot)
        created = [
            self._new_plot(version, number, to_multipolygon(part), DigitizationMethod.MANUAL)
            for part in parts
        ]
        for part in created:
            self._audit.record(
                ctx,
                "plot.split_part",
                "khasra_plot",
                str(part.id),
                after={"split_from": str(plot_id)},
            )
        self._touch(version)
        self._audit.record(
            ctx,
            "plot.split",
            "khasra_plot",
            str(plot_id),
            before=before,
            after={"new_plot_ids": [str(p.id) for p in created]},
        )
        return PlotChangeResult(
            created=[plot_feature(p) for p in created],
            deleted=[plot_id],
            warnings=["New parts keep the original Khasra number; assign their new numbers."],
        )

    def merge(
        self, version_id: uuid.UUID, body: PlotMerge, ctx: RequestContext
    ) -> PlotChangeResult:
        version = self._editable(version_id)
        ids = list(dict.fromkeys(body.plot_ids))
        plots = self._plots.get_many(version.id, ids)
        if len(plots) != len(ids):
            raise NotFoundError("One or more plots were not found in this map version")
        merged = unary_union([to_shape(p.geometry) for p in plots])
        if merged.geom_type != "Polygon":
            raise UnprocessableError(
                "Plots to merge must be adjacent (the union must be one polygon)"
            )
        before = [_snapshot(p) for p in plots]
        for p in plots:
            self._plots.delete(p)
        new = self._new_plot(
            version, body.khasra_number, to_multipolygon(merged), DigitizationMethod.MANUAL
        )
        self._touch(version)
        self._audit.record(
            ctx,
            "plot.merge",
            "khasra_plot",
            str(new.id),
            before={"plots": before},
            after=_snapshot(new),
        )
        return PlotChangeResult(created=[plot_feature(new)], deleted=ids)

    def verify(self, version_id: uuid.UUID, plot_ids: list[uuid.UUID], ctx: RequestContext) -> int:
        """Human verification that geometry and Khasra number match the source map."""
        version = self._editable(version_id)
        plots = self._plots.get_many(version.id, list(dict.fromkeys(plot_ids)))
        if len(plots) != len(set(plot_ids)):
            raise NotFoundError("One or more plots were not found in this map version")
        now = datetime.now(UTC)
        for p in plots:
            if ctx.actor_id is not None and self._last_editor(p) == ctx.actor_id:
                raise ForbiddenError("A plot cannot be verified by the person who digitized it")
            p.validation_status = PlotValidationStatus.VERIFIED
            p.verified_by = ctx.actor_id
            p.verified_at = now
        version.validation_status = ValidationStatus.NOT_VALIDATED
        self._s.flush()
        self._audit.record(
            ctx,
            "plot.verify",
            "map_version",
            str(version.id),
            after={"plot_ids": [str(p.id) for p in plots]},
        )
        return len(plots)

    # ------------------------------------------------------------------ import
    def start_import(
        self, version_id: uuid.UUID, body: PlotImport, ctx: RequestContext
    ) -> ProcessingJob:
        """Queue import of a vector source (GeoJSON / Shapefile) as *unverified* plots."""
        version = self._version(version_id, for_update=True)
        if version.source_format.is_raster:
            raise InvalidStateError("Import is for vector sources; digitize raster maps manually")
        self._require_draft(version)
        if version.processing_status not in {
            ProcessingStatus.CONVERTED,
            ProcessingStatus.DIGITIZED,
        }:
            raise InvalidStateError("The file must be inspected successfully before import")
        if self._job_repo.active_for_version(version.id) is not None:
            raise InvalidStateError("A job is already queued or running for this map version")
        layers = (version.source_metadata or {}).get("layers") or []
        if not layers:
            raise InvalidStateError("No vector layer information; re-run processing")
        if body.khasra_field not in (layers[0].get("fields") or []):
            raise UnprocessableError(
                f"Field {body.khasra_field!r} not found; available: {layers[0].get('fields')}"
            )
        embedded = (layers[0].get("embedded_crs") or {}).get("epsg")
        try:
            given = normalise_epsg(body.source_crs) if body.source_crs else None
        except CrsValidationError as exc:
            raise UnprocessableError(str(exc)) from exc
        if embedded is None and given is None:
            raise UnprocessableError("The file has no CRS; source_crs must be given explicitly")
        if embedded is not None and given is not None and given != f"EPSG:{embedded}":
            raise UnprocessableError(f"source_crs must match the file's CRS EPSG:{embedded}")
        if embedded is not None and given is None:
            raise UnprocessableError(
                f"Confirm the file's CRS by passing source_crs='EPSG:{embedded}'"
            )
        existing = self._plots.count_for_version(version.id)
        if existing and not body.replace_existing:
            raise InvalidStateError(
                f"This version already has {existing} plots; set replace_existing to re-import"
            )
        if given is None:  # unreachable: guarded above
            raise UnprocessableError("source_crs is required")
        job = self._jobs.create_job(
            JobType.PLOT_IMPORT,
            version,
            version.village_map.village_id,
            ctx.actor_id,
            {
                "khasra_field": body.khasra_field,
                "source_crs": given,
                "replace_existing": body.replace_existing,
            },
        )
        self._audit.record(
            ctx, "plot.import.start", "map_version", str(version.id), after=job.params
        )
        self._jobs.commit_and_dispatch(job)
        return job

    def numbering_task(self, version_id: uuid.UUID) -> NumberingTask:
        version = self._editable(version_id)
        crs = version.source_crs
        if not crs:
            raise InvalidStateError("The map version has no confirmed CRS")
        srid = int(crs.split(":")[1])
        rows = self._s.execute(
            select(
                KhasraPlot.id,
                func.ST_X(func.ST_Transform(func.ST_PointOnSurface(KhasraPlot.geometry), srid)),
                func.ST_Y(func.ST_Transform(func.ST_PointOnSurface(KhasraPlot.geometry), srid)),
            ).where(KhasraPlot.map_version_id == version.id)
        ).all()
        return NumberingTask(
            map_version_id=version.id,
            crs=crs,
            points=[(r[0], round(float(r[1]), 3), round(float(r[2]), 3)) for r in rows],
        )

    def apply_numbering(
        self, version_id: uuid.UUID, body: NumberingResult, ctx: RequestContext
    ) -> NumberingSummary:
        """Set plot numbers reported by an authority for interior points (unverified)."""
        version = self._editable(version_id)
        plots = {p.id: p for p in self._plots.list_for_version(version.id)}
        numbered = not_found = unknown = 0
        changes: list[dict[str, str]] = []
        for plot_id, raw in body.results:
            plot = plots.get(plot_id)
            if plot is None:
                unknown += 1
                continue
            if not raw or not raw.strip():
                not_found += 1
                continue
            number = self._number(raw)
            if number != plot.khasra_number:
                changes.append({"plot_id": str(plot.id), "from": plot.khasra_number, "to": number})
                plot.khasra_number = number
                plot.khasra_number_normalized = normalize_khasra_number(number)
                self._unverify(plot)
            existing = next((a for a in plot.attributes if a.key == "authority_number"), None)
            if existing is None:
                plot.attributes.append(
                    KhasraAttribute(key="authority_number", value=number, source=body.source)
                )
            else:
                existing.value, existing.source = number, body.source
            numbered += 1
        # Pieces of one plot (split by text or lines in the source image) that received
        # the same authority number are merged back into a single plot.
        groups: dict[str, list[KhasraPlot]] = {}
        numbered_ids = {pid for pid, raw in body.results if raw and raw.strip()}
        for p in plots.values():
            if p.id in numbered_ids:
                groups.setdefault(p.khasra_number_normalized, []).append(p)
        merged = 0
        for pieces in groups.values():
            if len(pieces) < 2:
                continue
            keep, rest = pieces[0], pieces[1:]
            union = unary_union([to_shape(p.geometry) for p in pieces])
            try:
                geom = to_multipolygon(union)
            except GeometryError:
                continue
            keep.geometry = from_shape(geom, srid=API_SRID)
            keep.area_sq_m = geodesic_area_sq_m(geom)
            self._unverify(keep)
            for p in rest:
                self._s.delete(p)
                del plots[p.id]
                merged += 1
        self._s.flush()
        counts: dict[str, int] = {}
        for p in plots.values():
            counts[p.khasra_number_normalized] = counts.get(p.khasra_number_normalized, 0) + 1
        duplicates = sum(1 for c in counts.values() if c > 1)
        self._touch(version)
        self._audit.record(
            ctx,
            "plot.numbering.apply",
            "map_version",
            str(version.id),
            after={
                "source": body.source,
                "numbered": numbered,
                "not_found": not_found,
                "changed": len(changes),
                "merged_pieces": merged,
                "changes": changes[:2000],
            },
        )
        return NumberingSummary(
            numbered=numbered,
            not_found=not_found,
            unknown_plots=unknown,
            merged_pieces=merged,
            duplicate_numbers=duplicates,
            distinct_numbers=sum(
                1 for k in counts if not k.startswith(UNLABELLED_PREFIX.casefold())
            ),
        )

    def start_extraction(
        self, version_id: uuid.UUID, body: PlotExtract, ctx: RequestContext
    ) -> ProcessingJob:
        """Queue automatic plot extraction from a georeferenced raster (draft plots)."""
        version = self._version(version_id, for_update=True)
        if not version.source_format.is_raster:
            raise InvalidStateError("Automatic extraction is for scanned/image maps")
        self._require_draft(version)
        gt = (version.transformation_params or {}).get("geotransform")
        if version.processing_status is not ProcessingStatus.GEOREFERENCED or not gt:
            raise InvalidStateError("Georeference this map before extracting plots")
        if self._job_repo.active_for_version(version.id) is not None:
            raise InvalidStateError("A job is already queued or running for this map version")
        existing = self._plots.count_for_version(version.id)
        if existing and not body.replace_existing:
            raise InvalidStateError(
                f"This version already has {existing} plots; set replace_existing to replace them"
            )
        job = self._jobs.create_job(
            JobType.PLOT_EXTRACTION,
            version,
            version.village_map.village_id,
            ctx.actor_id,
            body.model_dump() | {"target_crs": version.source_crs, "geotransform": list(gt)},
        )
        self._audit.record(
            ctx, "plot.extract.start", "map_version", str(version.id), after=body.model_dump()
        )
        self._jobs.commit_and_dispatch(job)
        return job

    # ------------------------------------------------------------------ helpers
    def _last_editor(self, plot: KhasraPlot) -> uuid.UUID | None:
        """Four-eyes principle: whoever last drew/numbered a plot may not verify it."""
        return self._s.scalar(
            select(AuditLog.actor_user_id)
            .where(
                AuditLog.entity_type == "khasra_plot",
                AuditLog.entity_id == str(plot.id),
                AuditLog.action.in_(list(_EDIT_ACTIONS)),
            )
            .order_by(AuditLog.id.desc())
            .limit(1)
        )

    def _new_plot(
        self, version: MapVersion, number: str, geom: MultiPolygon, method: DigitizationMethod
    ) -> KhasraPlot:
        cleaned = self._number(number)
        plot = KhasraPlot(
            id=uuid.uuid4(),
            village_id=version.village_map.village_id,
            map_version_id=version.id,
            khasra_number=cleaned,
            khasra_number_normalized=normalize_khasra_number(cleaned),
            geometry=from_shape(geom, srid=API_SRID),
            area_sq_m=geodesic_area_sq_m(geom),
            digitization_method=method,
            validation_status=PlotValidationStatus.UNVERIFIED,
        )
        self._plots.add(plot)
        return plot

    @staticmethod
    def _number(number: str) -> str:
        try:
            return clean_khasra_number(number)
        except GeometryError as exc:
            raise UnprocessableError(str(exc)) from exc

    @staticmethod
    def _geometry(geojson: dict[str, Any], auto_repair: bool) -> tuple[MultiPolygon, str | None]:
        try:
            parsed = parse_plot_geometry(geojson, auto_repair=auto_repair)
        except GeometryError as exc:
            raise UnprocessableError(str(exc)) from exc
        return parsed.geometry, parsed.repair_reason

    @staticmethod
    def _unverify(plot: KhasraPlot) -> None:
        plot.validation_status = PlotValidationStatus.UNVERIFIED
        plot.verified_by = None
        plot.verified_at = None

    def _touch(self, version: MapVersion) -> None:
        version.validation_status = ValidationStatus.NOT_VALIDATED
        version.validation_report = None
        village = version.village_map.village
        if village.onboarding_status in {
            OnboardingStatus.PENDING_MAP,
            OnboardingStatus.MAP_UPLOADED,
            OnboardingStatus.GEOREFERENCING,
            OnboardingStatus.VALIDATING,
        }:
            village.onboarding_status = OnboardingStatus.DIGITIZING
        self._s.flush()

    def _version(self, version_id: uuid.UUID, *, for_update: bool = False) -> MapVersion:
        version = self._maps.get_version(version_id, for_update=for_update)
        if version is None:
            raise NotFoundError("Map version not found")
        return version

    @staticmethod
    def _require_draft(version: MapVersion) -> None:
        if version.publication_status is not PublicationStatus.DRAFT:
            raise InvalidStateError("Published or superseded map versions cannot be edited")

    def _editable(self, version_id: uuid.UUID) -> MapVersion:
        version = self._version(version_id, for_update=True)
        self._require_draft(version)
        status = version.processing_status
        if version.source_format.is_raster and status is not ProcessingStatus.GEOREFERENCED:
            raise InvalidStateError("Georeference this map before digitizing plots")
        if not version.source_format.is_raster and status is not ProcessingStatus.DIGITIZED:
            raise InvalidStateError("Import the vector file's plots before editing them")
        return version

    def _editable_plot(self, plot_id: uuid.UUID) -> tuple[KhasraPlot, MapVersion]:
        plot = self._plots.get(plot_id, for_update=True)
        if plot is None:
            raise NotFoundError("Plot not found")
        return plot, self._editable(plot.map_version_id)
