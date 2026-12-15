"""Geometry validation of a map version's Khasra plots (pipeline STEP 6).

All checks run in PostGIS so they use the GIST index and geodesic areas
(``geometry::geography``, square metres). Nothing is repaired here.

Errors block publication; warnings must be explicitly acknowledged when publishing.
"""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import InvalidStateError, NotFoundError
from app.models.enums import OnboardingStatus, PublicationStatus, ValidationStatus
from app.models.maps import MapVersion
from app.repositories.map_repository import MapRepository
from app.services.audit_service import AuditService, RequestContext
from app.spatial.geometry import UNLABELLED_PREFIX

logger = structlog.get_logger(__name__)

_MAX_ISSUES_PER_CHECK = 200
# Overlaps smaller than this are floating-point artefacts of shared edges, not data errors.
_NUMERICAL_NOISE_SQ_M = 0.01
_CRACK_DEG = 1e-7

_INVALID_SQL = """
SELECT id, khasra_number, ST_IsValidReason(geometry) AS reason,
       ST_X(ST_PointOnSurface(ST_MakeValid(geometry))) AS lon,
       ST_Y(ST_PointOnSurface(ST_MakeValid(geometry))) AS lat
FROM khasra_plots WHERE map_version_id = :v AND NOT ST_IsValid(geometry)
"""

_BLANK_SQL = """
SELECT id, khasra_number FROM khasra_plots
WHERE map_version_id = :v AND btrim(khasra_number_normalized) = ''
"""

_UNLABELLED_SQL = """
SELECT id FROM khasra_plots
WHERE map_version_id = :v AND khasra_number LIKE :prefix
ORDER BY khasra_number
"""

_DUPLICATE_SQL = """
SELECT khasra_number_normalized AS number, array_agg(id ORDER BY id) AS ids,
       array_agg(khasra_number ORDER BY id) AS numbers
FROM khasra_plots WHERE map_version_id = :v
GROUP BY khasra_number_normalized HAVING count(*) > 1
"""

# a.id < b.id visits each pair once; && uses the GIST index before the exact test.
_OVERLAP_SQL = """
WITH valid AS (
  SELECT id, khasra_number, geometry FROM khasra_plots
  WHERE map_version_id = :v AND ST_IsValid(geometry)
)
SELECT a.id AS a_id, b.id AS b_id, a.khasra_number AS a_num, b.khasra_number AS b_num,
       ST_Area(ST_Intersection(a.geometry, b.geometry)::geography) AS area,
       ST_X(ST_PointOnSurface(ST_Intersection(a.geometry, b.geometry))) AS lon,
       ST_Y(ST_PointOnSurface(ST_Intersection(a.geometry, b.geometry))) AS lat
FROM valid a JOIN valid b ON a.id < b.id AND a.geometry && b.geometry
WHERE ST_Relate(a.geometry, b.geometry, '2********')
  AND ST_Area(ST_Intersection(a.geometry, b.geometry)::geography) >= :noise
"""

# Holes in the union of all plots = areas inside the mapped extent not covered by any plot.
# Shared edges with T-junctions are never bit-identical after reprojection, leaving
# hairline cracks that would connect a real gap to the outside. Buffering out and back
# in by :crack (degrees, ~1 cm) closes cracks narrower than ~2 cm before finding holes.
_GAP_SQL = """
WITH u AS (
  SELECT ST_Buffer(ST_Union(ST_Buffer(geometry, :crack, 'join=mitre')), -:crack, 'join=mitre') AS g
  FROM khasra_plots
  WHERE map_version_id = :v AND ST_IsValid(geometry)
), polys AS (
  SELECT (ST_Dump(g)).geom AS p FROM u
), rings AS (
  SELECT ST_MakePolygon(ST_InteriorRingN(p, n)) AS hole
  FROM polys, generate_series(1, ST_NumInteriorRings(p)) AS n
)
SELECT ST_Area(hole::geography) AS area,
       ST_X(ST_PointOnSurface(hole)) AS lon, ST_Y(ST_PointOnSurface(hole)) AS lat
FROM rings
"""

_OUTSIDE_SQL = """
SELECT p.id, p.khasra_number,
       ST_Area(ST_Difference(p.geometry, :boundary_geom)::geography) AS area
FROM khasra_plots p
WHERE p.map_version_id = :v AND ST_IsValid(p.geometry)
  AND NOT ST_CoveredBy(p.geometry, :boundary_geom)
"""

_AREA_SQL = """
SELECT id, khasra_number, ST_Area(geometry::geography) AS area FROM khasra_plots
WHERE map_version_id = :v AND ST_IsValid(geometry)
  AND (ST_Area(geometry::geography) < :min_area OR ST_Area(geometry::geography) > :max_area)
"""

_UNVERIFIED_SQL = """
SELECT count(*) FROM khasra_plots WHERE map_version_id = :v AND validation_status <> 'verified'
"""

_COUNT_SQL = "SELECT count(*) FROM khasra_plots WHERE map_version_id = :v"


def _issue(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message} | {k: v for k, v in extra.items() if v is not None}


def _loc(row: Any) -> list[float] | None:
    return [round(row.lon, 7), round(row.lat, 7)] if row.lon is not None else None


class ValidationService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self._s = session
        self._settings = settings
        self._maps = MapRepository(session)
        self._audit = AuditService(session)

    def validate(self, version_id: uuid.UUID, ctx: RequestContext) -> dict[str, Any]:
        version = self._maps.get_version(version_id, for_update=True)
        if version is None:
            raise NotFoundError("Map version not found")
        if version.publication_status is not PublicationStatus.DRAFT:
            raise InvalidStateError("Only draft map versions are validated")
        report = self.build_report(version)
        version.validation_report = report
        version.validation_status = (
            ValidationStatus.INVALID
            if report["errors"]
            else ValidationStatus.WARNINGS
            if report["warnings"]
            else ValidationStatus.VALID
        )
        village = version.village_map.village
        if village.onboarding_status is OnboardingStatus.DIGITIZING:
            village.onboarding_status = OnboardingStatus.VALIDATING
        self._s.flush()
        self._audit.record(
            ctx,
            "map.validate",
            "map_version",
            str(version.id),
            after={"status": version.validation_status.value, "summary": report["summary"]},
        )
        return report

    def build_report(self, version: MapVersion) -> dict[str, Any]:
        s = self._settings
        v = {"v": version.id}
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        q = self._s.execute

        count = int(q(text(_COUNT_SQL), v).scalar_one())
        if count == 0:
            errors.append(_issue("no_plots", "The map version has no Khasra plots"))

        for row in q(text(_INVALID_SQL), v):
            errors.append(
                _issue(
                    "invalid_geometry",
                    f"Plot {row.khasra_number}: {row.reason}",
                    plot_ids=[str(row.id)],
                    location=_loc(row),
                )
            )
        for row in q(text(_BLANK_SQL), v):
            errors.append(
                _issue("missing_khasra_number", "Plot has no Khasra number", plot_ids=[str(row.id)])
            )
        prefix = {"prefix": f"{UNLABELLED_PREFIX}%"}
        unlabelled = [str(r.id) for r in q(text(_UNLABELLED_SQL), v | prefix)]
        if unlabelled:
            errors.append(
                _issue(
                    "unlabelled_plot",
                    f"{len(unlabelled)} automatically extracted plot(s) still need a Khasra number",
                    plot_ids=unlabelled[:_MAX_ISSUES_PER_CHECK],
                    count=len(unlabelled),
                )
            )
        for row in q(text(_DUPLICATE_SQL), v):
            errors.append(
                _issue(
                    "duplicate_khasra_number",
                    f"Khasra number {row.numbers[0]!r} is used by {len(row.ids)} plots",
                    plot_ids=[str(i) for i in row.ids],
                )
            )
        for row in q(text(_OVERLAP_SQL), v | {"noise": _NUMERICAL_NOISE_SQ_M}):
            target = errors if row.area > s.validation_overlap_tolerance_sq_m else warnings
            target.append(
                _issue(
                    "overlap" if target is errors else "overlap_sliver",
                    f"Plots {row.a_num} and {row.b_num} overlap by {row.area:.2f} m²",
                    plot_ids=[str(row.a_id), str(row.b_id)],
                    area_sq_m=round(row.area, 3),
                    location=_loc(row),
                )
            )
        for row in q(text(_GAP_SQL), v | {"crack": _CRACK_DEG}):
            if row.area > s.validation_gap_tolerance_sq_m:
                warnings.append(
                    _issue(
                        "gap",
                        f"Unmapped gap of {row.area:.1f} m² inside the mapped area "
                        "(may be legitimate, e.g. an unnumbered road or water body)",
                        area_sq_m=round(row.area, 3),
                        location=_loc(row),
                    )
                )
        for row in q(
            text(_AREA_SQL),
            v
            | {
                "min_area": s.validation_min_plot_area_sq_m,
                "max_area": s.validation_max_plot_area_sq_m,
            },
        ):
            warnings.append(
                _issue(
                    "implausible_area",
                    f"Plot {row.khasra_number} has an unusual area of {row.area:.1f} m²",
                    plot_ids=[str(row.id)],
                    area_sq_m=round(row.area, 3),
                )
            )

        self._check_extent(version, errors, warnings)

        unverified = int(q(text(_UNVERIFIED_SQL), v).scalar_one())
        if unverified:
            errors.append(
                _issue(
                    "unverified_plots",
                    f"{unverified} plot(s) have not been verified by a reviewer",
                    count=unverified,
                )
            )

        truncated = False
        for bucket in (errors, warnings):
            if len(bucket) > _MAX_ISSUES_PER_CHECK * 5:
                del bucket[_MAX_ISSUES_PER_CHECK * 5 :]
                truncated = True
        return {
            "validated_at": datetime.now(UTC).isoformat(),
            "plot_count": count,
            "errors": errors,
            "warnings": warnings,
            "truncated": truncated,
            "summary": {
                "errors": _counts(errors),
                "warnings": _counts(warnings),
            },
            "tolerances": {
                "overlap_sq_m": s.validation_overlap_tolerance_sq_m,
                "gap_sq_m": s.validation_gap_tolerance_sq_m,
                "min_plot_area_sq_m": s.validation_min_plot_area_sq_m,
                "max_plot_area_sq_m": s.validation_max_plot_area_sq_m,
                "outside_sq_m": s.validation_outside_tolerance_sq_m,
            },
        }

    def _check_extent(
        self, version: MapVersion, errors: list[dict[str, Any]], warnings: list[dict[str, Any]]
    ) -> None:
        """Plots must lie inside the village boundary (if one exists) and inside the
        georeferenced map footprint (catches coordinate transformation mistakes)."""
        s = self._settings
        village = version.village_map.village
        village_id = village.id
        has_boundary = self._s.execute(
            text("SELECT boundary IS NOT NULL FROM villages WHERE id = :id"), {"id": village_id}
        ).scalar_one()
        derived = (village.boundary_source or "").startswith("derived_from_plots:")
        if has_boundary and derived:
            # A boundary derived from an earlier version's plots must not constrain a new
            # version (that would be circular); it is re-derived on publication.
            warnings.append(
                _issue(
                    "derived_village_boundary",
                    "The village boundary was derived from previously published plots and will be "
                    "re-derived from this version on publication",
                )
            )
        elif has_boundary:
            sql = _OUTSIDE_SQL.replace(
                ":boundary_geom", "(SELECT boundary FROM villages WHERE id = :vid)"
            )
            for row in self._s.execute(text(sql), {"v": version.id, "vid": village_id}):
                if row.area > s.validation_outside_tolerance_sq_m:
                    errors.append(
                        _issue(
                            "outside_village",
                            f"Plot {row.khasra_number} extends {row.area:.1f} m² outside the "
                            "village boundary",
                            plot_ids=[str(row.id)],
                            area_sq_m=round(row.area, 3),
                        )
                    )
        else:
            warnings.append(
                _issue(
                    "no_village_boundary",
                    "The village has no boundary; on publication it will be derived from the plots",
                )
            )

        footprint = ((version.transformation_params or {}).get("output") or {}).get(
            "wgs84_footprint"
        )
        if footprint:
            # 0.5 m buffer absorbs floating-point noise along the sheet edges.
            sql = _OUTSIDE_SQL.replace(
                ":boundary_geom",
                "ST_Buffer(ST_SetSRID(ST_GeomFromGeoJSON(:fp), 4326)::geography, 0.5)::geometry",
            )
            for row in self._s.execute(text(sql), {"v": version.id, "fp": json.dumps(footprint)}):
                if row.area > s.validation_outside_tolerance_sq_m:
                    errors.append(
                        _issue(
                            "outside_map_extent",
                            f"Plot {row.khasra_number} extends {row.area:.1f} m² beyond the "
                            "georeferenced map; check the georeferencing or the plot",
                            plot_ids=[str(row.id)],
                            area_sq_m=round(row.area, 3),
                        )
                    )


def _counts(issues: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in issues:
        out[i["code"]] = out.get(i["code"], 0) + 1
    return out
