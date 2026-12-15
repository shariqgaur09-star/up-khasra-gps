"""Import every model so ``Base.metadata`` is complete (Alembic, tests)."""

from app.models.geography import District, State, Tehsil, Village, VillageAlias
from app.models.khasra import KhasraAttribute, KhasraPlot
from app.models.maps import MapControlPoint, MapVersion, VillageMap
from app.models.system import AuditLog, ProcessingJob, Role, SyncSession, User, user_roles

__all__ = [
    "AuditLog",
    "District",
    "KhasraAttribute",
    "KhasraPlot",
    "MapControlPoint",
    "MapVersion",
    "ProcessingJob",
    "Role",
    "State",
    "SyncSession",
    "Tehsil",
    "User",
    "Village",
    "VillageAlias",
    "VillageMap",
    "user_roles",
]
