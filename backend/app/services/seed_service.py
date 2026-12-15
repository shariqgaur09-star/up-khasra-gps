"""Idempotent import of reference metadata (roles, admin hierarchy, villages).

Only creates missing records; never overwrites data edited by administrators and
never creates geometry. New villages start in ``pending_map``.
"""

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import structlog
from sqlalchemy.orm import Session

from app.models.system import Role
from app.repositories.geography_repository import GeographyRepository, RoleRepository
from app.schemas.seed import MetadataSeedFile
from app.services.audit_service import SYSTEM_CONTEXT, AuditService
from app.services.village_service import VillageService

logger = structlog.get_logger(__name__)


@dataclass
class SeedReport:
    roles_created: list[str] = field(default_factory=list)
    villages_created: list[str] = field(default_factory=list)
    villages_existing: list[str] = field(default_factory=list)


def load_seed_file(path: Path | None = None) -> MetadataSeedFile:
    if path is None:
        raw = resources.files("app.seed").joinpath("initial_metadata.json").read_text("utf-8")
    else:
        raw = path.read_text("utf-8")
    return MetadataSeedFile.model_validate(json.loads(raw))


class SeedService:
    def __init__(self, session: Session) -> None:
        self._geo = GeographyRepository(session)
        self._roles = RoleRepository(session)
        self._villages = VillageService(session)
        self._audit = AuditService(session)

    def apply(self, data: MetadataSeedFile) -> SeedReport:
        report = SeedReport()
        for role in data.roles:
            if self._roles.get_by_name(role.name) is None:
                self._roles.add(Role(name=role.name, description=role.description))
                report.roles_created.append(role.name)
        for v in data.villages:
            if self._geo.get_village_by_code(v.village_code) is not None:
                report.villages_existing.append(v.village_code)
                continue
            self._villages.create_from_spec(v)
            self._audit.record(
                SYSTEM_CONTEXT, "village.seed", "village", v.village_code, after={"name": v.name}
            )
            report.villages_created.append(v.village_code)
        logger.info("seed_applied", **report.__dict__)
        return report
