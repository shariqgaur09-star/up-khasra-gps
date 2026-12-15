"""Two-stage GPS lookup (village, then Khasra plot) over *published* data only.

Stage A finds villages whose boundary covers the point (``ST_Covers`` so boundary
points count) and villages within the GPS accuracy radius. Stage B queries only the
plots of those villages' currently published map versions, using the GIST index
(``&&`` with an expanded box) before exact geodesic distance tests.

A single Khasra number is returned only when it is the sole plausible answer: exactly
one plot contains the point, no other plot lies within the accuracy radius, and the
accuracy is good enough. Otherwise the caller gets a status and a candidate list.
"""

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.models.geography import Village
from app.models.maps import MapVersion
from app.repositories.geography_repository import GeographyRepository
from app.schemas.lookup import (
    AccuracyClass,
    GpsFix,
    LookupResponse,
    LookupStatus,
    MapAccuracy,
    PlotCandidate,
    PlotSummary,
    PublishedVersionRef,
    VillageDetectResponse,
)
from app.schemas.villages import VillageSummary
from app.services.village_service import to_summary

_METRES_PER_DEGREE = 111_320.0
_MAX_CANDIDATES = 10
# A point this close to a plot counts as inside it: shared edges are never bit-identical
# after reprojection, so an on-boundary point must report *both* neighbours.
_EDGE_TOLERANCE_M = 0.05

_COVERING_VILLAGES_SQL = """
WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g)
SELECT v.village_code FROM villages v, pt
WHERE v.is_active AND v.current_published_version_id IS NOT NULL
  AND v.boundary && pt.g AND ST_Covers(v.boundary, pt.g)
ORDER BY v.village_code
"""

_NEARBY_VILLAGES_SQL = """
WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g)
SELECT v.village_code FROM villages v, pt
WHERE v.is_active AND v.current_published_version_id IS NOT NULL
  AND v.boundary && ST_Expand(pt.g, :deg)
  AND ST_DWithin(v.boundary::geography, pt.g::geography, :radius)
ORDER BY ST_Distance(v.boundary::geography, pt.g::geography), v.village_code
LIMIT 5
"""

_PLOT_CANDIDATES_SQL = """
WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g)
SELECT p.id, p.khasra_number, v.village_code,
       (ST_Covers(p.geometry, pt.g)
        OR ST_Distance(p.geometry::geography, pt.g::geography) <= :edge_tol) AS covers,
       ST_Distance(p.geometry::geography, pt.g::geography) AS dist
FROM khasra_plots p
JOIN villages v ON v.current_published_version_id = p.map_version_id
CROSS JOIN pt
WHERE v.village_code = ANY(:codes) AND v.is_active
  AND p.geometry && ST_Expand(pt.g, :deg)
  AND ST_DWithin(p.geometry::geography, pt.g::geography, :radius)
ORDER BY covers DESC, dist, p.khasra_number_normalized
LIMIT :limit
"""


def map_accuracy(version: MapVersion) -> MapAccuracy:
    return MapAccuracy(
        georeference_rmse_m=version.georeference_rmse_m,
        checkpoint_rmse_m=version.checkpoint_rmse_m,
        # Publication requires every plot to be verified (see ValidationService).
        plots_human_verified=True,
    )


def version_ref(version: MapVersion) -> PublishedVersionRef:
    return PublishedVersionRef(
        map_version_id=version.id,
        version_number=version.version_number,
        published_at=version.published_at,
    )


@dataclass(frozen=True)
class _Fix:
    lat: float
    lng: float
    accuracy: float
    klass: AccuracyClass

    def params(self, radius: float) -> dict[str, Any]:
        # Degrees covering `radius` metres in both axes (longitude shrinks with latitude).
        deg = radius / _METRES_PER_DEGREE / max(math.cos(math.radians(self.lat)), 0.01) * 1.1
        return {"lat": self.lat, "lng": self.lng, "radius": radius, "deg": deg}

    def model(self) -> GpsFix:
        return GpsFix(
            lat=self.lat, lng=self.lng, accuracy_m=self.accuracy, accuracy_class=self.klass
        )


class LookupService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self._s = session
        self._settings = settings
        self._geo = GeographyRepository(session)

    def classify(self, accuracy: float) -> AccuracyClass:
        t = self._settings.gps_accuracy
        if accuracy <= t.high_max_m:
            return AccuracyClass.HIGH
        if accuracy <= t.normal_max_m:
            return AccuracyClass.NORMAL
        if accuracy <= t.caution_max_m:
            return AccuracyClass.CAUTION
        if accuracy <= t.improve_max_m:
            return AccuracyClass.IMPROVE
        return AccuracyClass.UNRELIABLE

    # ------------------------------------------------------------------ stage A
    def detect_village(self, lat: float, lng: float, accuracy: float) -> VillageDetectResponse:
        fix = _Fix(lat, lng, accuracy, self.classify(accuracy))
        covering, nearby = self._villages(fix)
        if fix.klass is AccuracyClass.UNRELIABLE:
            status = "accuracy_too_low"
        elif len(covering) == 1:
            status = "found"
        elif covering:
            status = "ambiguous"
        else:
            status = "not_found"
        return VillageDetectResponse(
            status=status,
            gps=fix.model(),
            village=covering[0] if status == "found" else None,
            village_candidates=_unique(covering + nearby),
        )

    def _villages(self, fix: _Fix) -> tuple[list[VillageSummary], list[VillageSummary]]:
        p = fix.params(fix.accuracy)
        covering_codes = list(self._s.execute(text(_COVERING_VILLAGES_SQL), p).scalars())
        nearby_codes = [
            c
            for c in self._s.execute(text(_NEARBY_VILLAGES_SQL), p).scalars()
            if c not in covering_codes
        ]
        return self._summaries(covering_codes), self._summaries(nearby_codes)

    def _summaries(self, codes: list[str]) -> list[VillageSummary]:
        out = []
        for code in codes:
            village = self._geo.get_village_by_code(code)
            if village is not None:
                out.append(to_summary(village))
        return out

    # ------------------------------------------------------------------ stage B
    def lookup(self, lat: float, lng: float, accuracy: float) -> LookupResponse:
        fix = _Fix(lat, lng, accuracy, self.classify(accuracy))
        covering, nearby = self._villages(fix)

        def respond(
            status: LookupStatus,
            message: str,
            *,
            village: VillageSummary | None = None,
            plot: PlotSummary | None = None,
            candidates: list[PlotCandidate] | None = None,
            version: MapVersion | None = None,
        ) -> LookupResponse:
            return LookupResponse(
                status=status,
                message=message,
                gps=fix.model(),
                village=village,
                village_candidates=_unique(covering + nearby),
                plot=plot,
                candidates=candidates or [],
                map_version=version_ref(version) if version else None,
                map_accuracy=map_accuracy(version) if version else None,
            )

        if not covering:
            msg = "No published village map covers this location."
            if nearby:
                msg += (
                    " A published village is within the GPS accuracy radius; improve the GPS fix."
                )
            return respond(LookupStatus.OUTSIDE_COVERAGE, msg)
        if len(covering) > 1:
            candidates = self._plots(fix, [v.village_id for v in covering])
            return respond(
                LookupStatus.AMBIGUOUS_VILLAGE,
                "Village boundaries overlap at this location; choose the correct plot manually.",
                candidates=candidates,
            )

        village = covering[0]
        version = self._published_version(village.village_id)
        if fix.klass is AccuracyClass.UNRELIABLE:
            return respond(
                LookupStatus.ACCURACY_TOO_LOW,
                f"GPS accuracy is {accuracy:.0f} m; a plot cannot be identified reliably. "
                "Move to open sky and wait for a better fix.",
                village=village,
                version=version,
            )

        # Plots from every village plausibly within the accuracy circle (border cases).
        codes = [village.village_id] + [v.village_id for v in nearby]
        candidates = self._plots(fix, codes)
        containing = [c for c in candidates if c.contains_point]

        if not containing:
            return respond(
                LookupStatus.NO_PLOT,
                "The location is inside the village but not inside any published plot "
                "(for example a road or unmapped area).",
                village=village,
                candidates=candidates,
                version=version,
            )
        if fix.klass is AccuracyClass.IMPROVE:
            return respond(
                LookupStatus.IMPROVE_ACCURACY,
                f"GPS accuracy is {accuracy:.0f} m. "
                "Improve the GPS fix or choose the plot manually.",
                village=village,
                candidates=candidates,
                version=version,
            )
        if len(candidates) > 1:
            reason = (
                "The location is on a shared plot boundary."
                if len(containing) > 1
                else f"Other plots lie within the GPS accuracy of {accuracy:.0f} m."
            )
            return respond(
                LookupStatus.MULTIPLE_CANDIDATES,
                f"{reason} Choose the correct plot or improve the GPS fix.",
                village=village,
                candidates=candidates,
                version=version,
            )

        only = containing[0]
        area = self._s.execute(
            text("SELECT area_sq_m FROM khasra_plots WHERE id = :id"), {"id": only.plot_id}
        ).scalar_one()
        msg = "Plot identified."
        if fix.klass is AccuracyClass.CAUTION:
            msg += f" GPS accuracy is {accuracy:.0f} m; confirm on the map."
        return respond(
            LookupStatus.MATCH,
            msg,
            village=village,
            plot=PlotSummary(
                plot_id=only.plot_id,
                khasra_number=only.khasra_number,
                village_id=only.village_id,
                area_sq_m=area,
            ),
            candidates=candidates,
            version=version,
        )

    def _plots(self, fix: _Fix, codes: list[str]) -> list[PlotCandidate]:
        # At least half a metre so a point exactly on an edge still finds both neighbours.
        radius = max(fix.accuracy, 0.5)
        rows = self._s.execute(
            text(_PLOT_CANDIDATES_SQL),
            fix.params(radius)
            | {"codes": codes, "limit": _MAX_CANDIDATES, "edge_tol": _EDGE_TOLERANCE_M},
        )
        return [
            PlotCandidate(
                plot_id=r.id,
                khasra_number=r.khasra_number,
                village_id=r.village_code,
                contains_point=bool(r.covers),
                distance_m=round(float(r.dist), 2),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ helpers
    def published_village(self, village_code: str) -> tuple[Village, MapVersion]:
        village = self._geo.get_village_by_code(village_code)
        if village is None or not village.is_active:
            raise NotFoundError(f"Village {village_code!r} not found")
        version = village.current_published_version
        if version is None:
            raise NotFoundError(f"Village {village_code!r} has no published map yet")
        return village, version

    def _published_version(self, village_code: str) -> MapVersion:
        return self.published_village(village_code)[1]


def _unique(villages: list[VillageSummary]) -> list[VillageSummary]:
    seen: set[str] = set()
    out = []
    for v in villages:
        if v.village_id not in seen:
            seen.add(v.village_id)
            out.append(v)
    return out
