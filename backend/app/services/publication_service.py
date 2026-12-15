"""Publication and rollback of village map versions (pipeline STEP 7).

Exactly one map version per village is published at a time; GPS lookup only ever
queries that version. Publishing requires a fresh, error-free validation report (which
in turn requires every plot to be verified by a reviewer). Previous versions are kept
as ``superseded`` and can be restored.

Village boundary: if the village has no boundary, or its boundary was itself derived
from plots, the boundary is (re)derived as the union of the published version's plots
and recorded as such. An officially supplied boundary is never overwritten.
"""

import uuid
from datetime import UTC, datetime

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import InvalidStateError, NotFoundError, UnprocessableError
from app.models.enums import OnboardingStatus, PublicationStatus, ValidationStatus
from app.models.geography import Village
from app.models.maps import MapVersion
from app.repositories.geography_repository import GeographyRepository
from app.repositories.map_repository import MapRepository
from app.services.audit_service import AuditService, RequestContext

logger = structlog.get_logger(__name__)

DERIVED_BOUNDARY_PREFIX = "derived_from_plots:"

# Union of the plots, with hairline cracks between neighbours closed (buffer out/in by
# ~1 cm) and interior holes filled: an unmapped road or pond enclosed by plots is still
# inside the village, so lookups there report "no plot" rather than "outside".
_DERIVE_BOUNDARY_SQL = """
UPDATE villages SET
  boundary = (
    SELECT ST_Multi(ST_Union(ST_MakePolygon(ST_ExteriorRing(d.geom))))
    FROM (
      SELECT (ST_Dump(ST_CollectionExtract(ST_MakeValid(
               ST_Buffer(ST_Buffer(ST_UnaryUnion(ST_Collect(geometry)), 1e-7, 'join=mitre'),
                         -1e-7, 'join=mitre')), 3))).geom
      FROM khasra_plots WHERE map_version_id = :v
    ) d
  ),
  boundary_source = :source
WHERE id = :village
"""


class PublicationService:
    def __init__(self, session: Session) -> None:
        self._s = session
        self._maps = MapRepository(session)
        self._geo = GeographyRepository(session)
        self._audit = AuditService(session)

    def publish(
        self, version_id: uuid.UUID, acknowledge_warnings: bool, ctx: RequestContext
    ) -> MapVersion:
        version = self._maps.get_version(version_id, for_update=True)
        if version is None:
            raise NotFoundError("Map version not found")
        village = self._lock_village(version)
        if version.publication_status is not PublicationStatus.DRAFT:
            raise InvalidStateError(f"Map version is already {version.publication_status.value}")
        if (
            version.validation_status is ValidationStatus.NOT_VALIDATED
            or not version.validation_report
        ):
            raise InvalidStateError(
                "Validate the map version (after the last change) before publishing"
            )
        if version.validation_status is ValidationStatus.INVALID:
            raise InvalidStateError(
                "The validation report has errors", version.validation_report.get("summary")
            )
        if version.validation_status is ValidationStatus.WARNINGS and not acknowledge_warnings:
            raise UnprocessableError(
                "The validation report has warnings; review them and set acknowledge_warnings",
                version.validation_report.get("summary"),
            )
        if not version.source_crs:
            raise InvalidStateError("The map version has no confirmed coordinate reference system")

        previous_id = village.current_published_version_id
        self._activate(village, version, ctx)
        self._audit.record(
            ctx,
            "map.publish",
            "map_version",
            str(version.id),
            before={"published_version_id": str(previous_id) if previous_id else None},
            after={
                "village_code": village.village_code,
                "published_version_id": str(version.id),
                "warnings_acknowledged": version.validation_status is ValidationStatus.WARNINGS,
                "boundary_source": village.boundary_source,
            },
        )
        logger.info("map_published", village=village.village_code, map_version_id=str(version.id))
        return version

    def rollback(self, village_code: str, version_id: uuid.UUID, ctx: RequestContext) -> MapVersion:
        village = self._geo.get_village_by_code(village_code, for_update=True)
        if village is None:
            raise NotFoundError(f"Village {village_code!r} not found")
        version = self._maps.get_version(version_id, for_update=True)
        if version is None or version.village_map.village_id != village.id:
            raise NotFoundError("Map version not found for this village")
        if version.publication_status is not PublicationStatus.SUPERSEDED:
            raise InvalidStateError(
                "Only a previously published (superseded) version can be restored"
            )
        previous_id = village.current_published_version_id
        self._activate(village, version, ctx)
        self._audit.record(
            ctx,
            "map.rollback",
            "village",
            village.village_code,
            before={"published_version_id": str(previous_id) if previous_id else None},
            after={"published_version_id": str(version.id)},
        )
        return version

    def _activate(self, village: Village, version: MapVersion, ctx: RequestContext) -> None:
        if village.current_published_version_id is not None:
            current = self._maps.get_version(village.current_published_version_id, for_update=True)
            if current is not None and current.id != version.id:
                current.publication_status = PublicationStatus.SUPERSEDED
        version.publication_status = PublicationStatus.PUBLISHED
        version.published_at = datetime.now(UTC)
        version.published_by = ctx.actor_id
        village.current_published_version = version
        village.onboarding_status = OnboardingStatus.PUBLISHED
        self._s.flush()

        official = village.boundary_source and not village.boundary_source.startswith(
            DERIVED_BOUNDARY_PREFIX
        )
        has_boundary = self._s.execute(
            text("SELECT boundary IS NOT NULL FROM villages WHERE id = :id"), {"id": village.id}
        ).scalar_one()
        if not (has_boundary and official):
            self._s.execute(
                text(_DERIVE_BOUNDARY_SQL),
                {
                    "v": version.id,
                    "village": village.id,
                    "source": f"{DERIVED_BOUNDARY_PREFIX}{version.id}",
                },
            )
            self._s.expire(village, ["boundary", "boundary_source"])
        self._s.flush()

    def _lock_village(self, version: MapVersion) -> Village:
        village = self._geo.get_village_by_code(
            version.village_map.village.village_code, for_update=True
        )
        if village is None:  # pragma: no cover - FK guarantees existence
            raise NotFoundError("Village not found")
        return village
