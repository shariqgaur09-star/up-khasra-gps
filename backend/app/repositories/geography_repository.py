"""Data access for the administrative hierarchy and villages."""

from dataclasses import dataclass

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, defer, joinedload, selectinload

from app.models.enums import OnboardingStatus
from app.models.geography import District, State, Tehsil, Village, VillageAlias
from app.models.system import Role


@dataclass(frozen=True)
class VillageFilters:
    state_code: str | None = None
    district_code: str | None = None
    tehsil_code: str | None = None
    onboarding_status: OnboardingStatus | None = None
    published_only: bool = False
    include_inactive: bool = False
    search: str | None = None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class GeographyRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get_state(self, country: str, code: str) -> State | None:
        return self._s.scalar(select(State).where(State.country == country, State.code == code))

    def get_district(self, state: State, code: str) -> District | None:
        return self._s.scalar(
            select(District).where(District.state_id == state.id, District.code == code)
        )

    def get_tehsil(self, district: District, code: str) -> Tehsil | None:
        return self._s.scalar(
            select(Tehsil).where(Tehsil.district_id == district.id, Tehsil.code == code)
        )

    def get_village_by_code(self, village_code: str, *, for_update: bool = False) -> Village | None:
        stmt = self._with_hierarchy(select(Village)).where(Village.village_code == village_code)
        if for_update:
            stmt = stmt.with_for_update(of=Village).execution_options(populate_existing=True)
        return self._s.scalar(stmt)

    def list_villages(
        self, filters: VillageFilters, limit: int, offset: int
    ) -> tuple[list[Village], int]:
        base = select(Village).join(Village.tehsil).join(Tehsil.district).join(District.state)
        if not filters.include_inactive:
            base = base.where(Village.is_active.is_(True))
        if filters.published_only:
            base = base.where(Village.current_published_version_id.is_not(None))
        if filters.onboarding_status is not None:
            base = base.where(Village.onboarding_status == filters.onboarding_status)
        if filters.state_code:
            base = base.where(State.code == filters.state_code)
        if filters.district_code:
            base = base.where(District.code == filters.district_code)
        if filters.tehsil_code:
            base = base.where(Tehsil.code == filters.tehsil_code)
        if filters.search:
            pattern = f"%{_escape_like(filters.search)}%"
            alias_match = (
                select(VillageAlias.id)
                .where(VillageAlias.village_id == Village.id)
                .where(VillageAlias.alias.ilike(pattern, escape="\\"))
                .exists()
            )
            base = base.where(
                or_(
                    Village.name.ilike(pattern, escape="\\"),
                    Village.village_code.ilike(pattern, escape="\\"),
                    alias_match,
                )
            )
        total = self._s.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = self._s.scalars(
            self._with_hierarchy(base)
            .order_by(State.name, District.name, Tehsil.name, Village.name, Village.village_code)
            .limit(limit)
            .offset(offset)
        ).unique()
        return list(rows), total

    @staticmethod
    def _with_hierarchy(stmt: Select[Village]) -> Select[Village]:
        # Boundaries can be large; metadata reads never need them.
        return stmt.options(
            defer(Village.boundary),
            joinedload(Village.tehsil).joinedload(Tehsil.district).joinedload(District.state),
            selectinload(Village.aliases),
            joinedload(Village.current_published_version),
        )

    def has_boundary(self, village: Village) -> bool:
        return bool(
            self._s.scalar(select(Village.boundary.is_not(None)).where(Village.id == village.id))
        )

    def add(self, obj: State | District | Tehsil | Village | VillageAlias) -> None:
        self._s.add(obj)
        self._s.flush()


class RoleRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get_by_name(self, name: str) -> Role | None:
        return self._s.scalar(select(Role).where(Role.name == name))

    def add(self, role: Role) -> None:
        self._s.add(role)
        self._s.flush()
