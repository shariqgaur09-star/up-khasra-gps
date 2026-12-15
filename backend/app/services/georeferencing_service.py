"""Georeferencing of raster map versions (pipeline STEPS 3-4).

Workflow:
1. An operator replaces the version's ground control points (GCPs) and check points.
2. ``evaluate`` fits the chosen transformation on control points only and reports
   per-point residuals in metres; check points (never used in the fit) give an
   independent accuracy estimate.
3. ``georeference`` saves the result only if it passes configured thresholds, then a
   worker writes the georeferenced GeoTIFF.

The target CRS is always supplied explicitly by the operator; nothing is assumed.
"""

import uuid
from dataclasses import dataclass
from typing import Any

import numpy as np
import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import InvalidStateError, NotFoundError, UnprocessableError
from app.models.enums import (
    JobType,
    OnboardingStatus,
    ProcessingStatus,
    PublicationStatus,
    TransformationMethod,
    ValidationStatus,
)
from app.models.maps import MapControlPoint, MapVersion
from app.repositories.map_repository import MapRepository
from app.repositories.plot_repository import PlotRepository
from app.schemas.georeferencing import (
    ControlPointIn,
    ExtentGeoreferenceRequest,
    GeoreferenceRequest,
    GeoreferenceResult,
    PointResidual,
    Thresholds,
)
from app.schemas.maps import JobOut
from app.services.audit_service import AuditService, RequestContext
from app.services.job_service import JobDispatcher, JobService
from app.spatial.crs import (
    CrsValidationError,
    normalise_epsg,
    parse_epsg,
    require_metric_projected,
    transformer,
    validate_ground_coordinate,
)
from app.spatial.transform import (
    FittedAffine,
    FittedTransformation,
    FloatArray,
    TransformationError,
    get_transformation,
    rmse,
)

logger = structlog.get_logger(__name__)

_EDITABLE_STATUSES = {ProcessingStatus.CONVERTED, ProcessingStatus.GEOREFERENCED}


@dataclass
class _Evaluation:
    result: GeoreferenceResult
    residuals_by_id: dict[uuid.UUID, tuple[float, float, float]]
    params: dict[str, Any]


class GeoreferencingService:
    def __init__(
        self, session: Session, settings: Settings, dispatcher: JobDispatcher | None = None
    ) -> None:
        self._s = session
        self._settings = settings
        self._maps = MapRepository(session)
        self._jobs = JobService(session, dispatcher)
        self._audit = AuditService(session)

    # ------------------------------------------------------------ control points
    def list_control_points(self, version_id: uuid.UUID) -> list[MapControlPoint]:
        return list(self._version(version_id).control_points)

    def replace_control_points(
        self, version_id: uuid.UUID, points: list[ControlPointIn], ctx: RequestContext
    ) -> list[MapControlPoint]:
        version = self._editable_version(version_id)
        if len(points) > self._settings.georef_max_points:
            raise UnprocessableError(f"At most {self._settings.georef_max_points} points allowed")
        width, height = _raster_size(version)
        problems: list[dict[str, Any]] = []
        for i, p in enumerate(points):
            try:
                validate_ground_coordinate(p.ground_crs, p.ground_x, p.ground_y)
            except CrsValidationError as exc:
                problems.append({"index": i, "label": p.label, "error": str(exc)})
            if p.pixel_x > width or p.pixel_y > height:
                problems.append(
                    {
                        "index": i,
                        "label": p.label,
                        "error": f"Pixel ({p.pixel_x}, {p.pixel_y}) is outside the "
                        f"{width}x{height} image",
                    }
                )
        if problems:
            raise UnprocessableError("Invalid control points", problems)

        before = [_point_snapshot(cp) for cp in version.control_points]
        version.control_points.clear()
        self._s.flush()
        for p in points:
            version.control_points.append(
                MapControlPoint(
                    label=p.label,
                    pixel_x=p.pixel_x,
                    pixel_y=p.pixel_y,
                    ground_x=p.ground_x,
                    ground_y=p.ground_y,
                    ground_crs=normalise_epsg(p.ground_crs),
                    is_check_point=p.is_check_point,
                    created_by=ctx.actor_id,
                )
            )
        self._invalidate_georeferencing(version)
        self._s.flush()
        self._audit.record(
            ctx,
            "map.control_points.replace",
            "map_version",
            str(version.id),
            before={"points": before},
            after={"points": [_point_snapshot(cp) for cp in version.control_points]},
        )
        return list(version.control_points)

    # ------------------------------------------------------------ georeferencing
    def georeference(
        self, version_id: uuid.UUID, request: GeoreferenceRequest, ctx: RequestContext
    ) -> GeoreferenceResult:
        version = self._editable_version(version_id, for_update=not request.dry_run)
        evaluation = self._evaluate(version, request)
        result = evaluation.result
        if request.dry_run:
            return result
        if not result.acceptable:
            raise UnprocessableError(
                "Georeferencing does not meet the acceptance thresholds",
                result.model_dump(mode="json"),
            )

        for cp in version.control_points:
            rx, ry, rm = evaluation.residuals_by_id[cp.id]
            cp.residual_x, cp.residual_y, cp.residual_m = rx, ry, rm
        target = normalise_epsg(request.target_crs)
        version.source_crs = target
        version.transformation_method = request.method
        version.transformation_params = evaluation.params
        version.georeference_rmse_m = result.rmse_m
        version.checkpoint_rmse_m = result.checkpoint_rmse_m
        version.georeferenced_raster_key = None
        version.processing_status = (
            ProcessingStatus.CONVERTED
        )  # until the worker writes the GeoTIFF
        village = version.village_map.village
        if village.onboarding_status in {
            OnboardingStatus.PENDING_MAP,
            OnboardingStatus.MAP_UPLOADED,
        }:
            village.onboarding_status = OnboardingStatus.GEOREFERENCING

        job = self._jobs.create_job(
            JobType.GEOREFERENCE,
            version,
            village.id,
            ctx.actor_id,
            {"target_crs": target, "geotransform": evaluation.params["geotransform"]},
        )
        self._audit.record(
            ctx,
            "map.georeference",
            "map_version",
            str(version.id),
            after={
                "method": request.method.value,
                "target_crs": target,
                "rmse_m": result.rmse_m,
                "checkpoint_rmse_m": result.checkpoint_rmse_m,
                "control_points": result.control_point_count,
                "check_points": result.check_point_count,
                "job_id": str(job.id),
            },
        )
        logger.info("georeference_saved", map_version_id=str(version.id), target_crs=target)
        self._jobs.commit_and_dispatch(job)
        return result.model_copy(update={"saved": True, "job": JobOut.model_validate(job)})

    def georeference_from_extent(
        self, version_id: uuid.UUID, request: ExtentGeoreferenceRequest, ctx: RequestContext
    ) -> GeoreferenceResult:
        """Georeference an exact map export from its known extent (no manual points).

        The image corners become control points; interior points derived from the same
        extent serve as check points, so the fit is verified like any other.
        """
        min_x, min_y, max_x, max_y = request.bbox
        if not (max_x > min_x and max_y > min_y):
            raise UnprocessableError("bbox must be min_x, min_y, max_x, max_y with max > min")
        version = self._editable_version(version_id)
        width, height = _raster_size(version)

        def point(fx: float, fy: float, label: str, check: bool) -> ControlPointIn:
            return ControlPointIn(
                label=label,
                pixel_x=fx * width,
                pixel_y=fy * height,
                ground_x=min_x + fx * (max_x - min_x),
                ground_y=max_y - fy * (max_y - min_y),
                ground_crs=request.crs,
                is_check_point=check,
            )

        points = [
            point(0, 0, "NW", False),
            point(1, 0, "NE", False),
            point(1, 1, "SE", False),
            point(0, 1, "SW", False),
            point(0.5, 0.5, "C", True),
            point(0.25, 0.75, "Q", True),
        ]
        self.replace_control_points(version_id, points, ctx)
        return self.georeference(version_id, GeoreferenceRequest(target_crs=request.crs), ctx)

    def _evaluate(self, version: MapVersion, request: GeoreferenceRequest) -> _Evaluation:
        target = normalise_epsg(request.target_crs)
        controls = [cp for cp in version.control_points if not cp.is_check_point]
        checks = [cp for cp in version.control_points if cp.is_check_point]
        warnings: list[str] = []
        try:
            if request.method is TransformationMethod.AFFINE:
                require_metric_projected(target)
                metric = target
                fitted: FittedTransformation = get_transformation("affine").fit(
                    _pixels(controls), _ground(controls, target)
                )
                if len(controls) == 3:
                    warnings.append(
                        "Exactly 3 control points: the affine fit is exact, so RMSE 0 says "
                        "nothing about accuracy. Use at least 4, ideally 6+, spread over the map."
                    )
                elif len(controls) < 6:
                    warnings.append("Fewer than 6 control points; consider adding more.")
            else:
                fitted, metric = self._embedded(version, target, controls, warnings)
        except (TransformationError, CrsValidationError) as exc:
            raise UnprocessableError(str(exc)) from exc

        control_res = self._residuals_m(fitted, controls, target, metric)
        check_res = self._residuals_m(fitted, checks, target, metric)
        fit_rmse = rmse(control_res) if request.method is TransformationMethod.AFFINE else None
        check_rmse = rmse(check_res)

        s = self._settings
        problems: list[str] = []
        if len(checks) < s.georef_min_check_points:
            problems.append(
                f"At least {s.georef_min_check_points} independent check point(s) required "
                f"(have {len(checks)})"
            )
        if fit_rmse is not None and fit_rmse > s.georef_max_rmse_m:
            problems.append(f"Control-point RMSE {fit_rmse:.2f} m exceeds {s.georef_max_rmse_m} m")
        if check_rmse is not None and check_rmse > s.georef_max_checkpoint_rmse_m:
            problems.append(
                f"Check-point RMSE {check_rmse:.2f} m exceeds {s.georef_max_checkpoint_rmse_m} m"
            )

        residuals_by_id: dict[uuid.UUID, tuple[float, float, float]] = {}
        points: list[PointResidual] = []
        for cps, res in ((controls, control_res), (checks, check_res)):
            for cp, (dx, dy) in zip(cps, res, strict=True):
                dm = float(np.hypot(dx, dy))
                residuals_by_id[cp.id] = (float(dx), float(dy), dm)
                points.append(
                    PointResidual(
                        id=cp.id,
                        label=cp.label,
                        is_check_point=cp.is_check_point,
                        residual_x_m=float(dx),
                        residual_y_m=float(dy),
                        residual_m=dm,
                    )
                )
        params = fitted.to_params() | {"metric_crs": metric}
        result = GeoreferenceResult(
            method=request.method,
            target_crs=target,
            metric_crs=metric,
            control_point_count=len(controls),
            check_point_count=len(checks),
            rmse_m=fit_rmse,
            checkpoint_rmse_m=check_rmse,
            max_residual_m=max((p.residual_m for p in points), default=None),
            points=points,
            transformation_params=params,
            thresholds=Thresholds(
                max_rmse_m=s.georef_max_rmse_m,
                max_checkpoint_rmse_m=s.georef_max_checkpoint_rmse_m,
                min_check_points=s.georef_min_check_points,
            ),
            acceptable=not problems,
            problems=problems,
            warnings=warnings,
            saved=False,
        )
        return _Evaluation(result, residuals_by_id, params)

    def _embedded(
        self,
        version: MapVersion,
        target: str,
        controls: list[MapControlPoint],
        warnings: list[str],
    ) -> tuple[FittedTransformation, str]:
        meta = version.source_metadata or {}
        embedded = meta.get("embedded_crs") or {}
        gt = meta.get("embedded_geotransform")
        if not embedded or not gt:
            raise UnprocessableError("This map has no embedded georeferencing to confirm")
        if embedded.get("epsg") is None:
            raise UnprocessableError(
                "The embedded CRS has no EPSG code; georeference it with control points instead"
            )
        if f"EPSG:{embedded['epsg']}" != target:
            raise UnprocessableError(
                f"target_crs must equal the embedded CRS EPSG:{embedded['epsg']} to confirm it"
            )
        if controls:
            warnings.append("Control points are ignored for 'embedded'; only check points are used")
        crs = parse_epsg(target)
        metric_ok = crs.is_projected and {a.unit_name for a in crs.axis_info} == {"metre"}
        metric = target if metric_ok else normalise_epsg(self._settings.default_metric_crs)
        fitted = FittedAffine(a=(gt[0], gt[1], gt[2]), b=(gt[3], gt[4], gt[5]), method="embedded")
        return fitted, metric

    @staticmethod
    def _residuals_m(
        fitted: FittedTransformation, cps: list[MapControlPoint], target: str, metric: str
    ) -> FloatArray:
        if not cps:
            return np.zeros((0, 2))
        predicted = fitted.apply(_pixels(cps))
        observed = _ground(cps, target)
        if metric != target:
            to_metric = transformer(target, metric)
            predicted = np.column_stack(to_metric.transform(predicted[:, 0], predicted[:, 1]))
            observed = np.column_stack(to_metric.transform(observed[:, 0], observed[:, 1]))
        diff: FloatArray = predicted - observed
        return diff

    # ------------------------------------------------------------ helpers
    def _version(self, version_id: uuid.UUID, *, for_update: bool = False) -> MapVersion:
        version = self._maps.get_version(version_id, for_update=for_update)
        if version is None:
            raise NotFoundError("Map version not found")
        return version

    def _editable_version(self, version_id: uuid.UUID, *, for_update: bool = True) -> MapVersion:
        version = self._version(version_id, for_update=for_update)
        if not version.source_format.is_raster:
            raise InvalidStateError("Only raster maps are georeferenced with control points")
        if version.publication_status is not PublicationStatus.DRAFT:
            raise InvalidStateError("Published or superseded map versions cannot be changed")
        if version.processing_status not in _EDITABLE_STATUSES:
            raise InvalidStateError(
                f"Map must be processed first (status: {version.processing_status.value})"
            )
        if for_update and PlotRepository(self._s).count_for_version(version.id):
            raise InvalidStateError(
                "Plots were digitized on this georeferencing; delete them before changing it"
            )
        return version

    @staticmethod
    def _invalidate_georeferencing(version: MapVersion) -> None:
        """Changed points make any previous result stale; it must be recomputed."""
        version.source_crs = None
        version.transformation_method = None
        version.transformation_params = None
        version.georeference_rmse_m = None
        version.checkpoint_rmse_m = None
        version.georeferenced_raster_key = None
        version.validation_status = ValidationStatus.NOT_VALIDATED
        if version.processing_status is ProcessingStatus.GEOREFERENCED:
            version.processing_status = ProcessingStatus.CONVERTED


def _raster_size(version: MapVersion) -> tuple[int, int]:
    meta = version.source_metadata or {}
    return int(meta.get("width", 0)), int(meta.get("height", 0))


def _pixels(cps: list[MapControlPoint]) -> np.ndarray:
    return np.array([[cp.pixel_x, cp.pixel_y] for cp in cps], dtype=float).reshape(-1, 2)


def _ground(cps: list[MapControlPoint], target: str) -> np.ndarray:
    """Ground coordinates converted from each point's own CRS into ``target``."""
    out = np.zeros((len(cps), 2))
    for i, cp in enumerate(cps):
        if cp.ground_crs == target:
            out[i] = (cp.ground_x, cp.ground_y)
        else:
            out[i] = transformer(cp.ground_crs, target).transform(cp.ground_x, cp.ground_y)
    return out


def _point_snapshot(cp: MapControlPoint) -> dict[str, Any]:
    return {
        "label": cp.label,
        "pixel": [cp.pixel_x, cp.pixel_y],
        "ground": [cp.ground_x, cp.ground_y],
        "ground_crs": cp.ground_crs,
        "check": cp.is_check_point,
    }
