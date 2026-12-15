"""Village metadata management (generic: no village is special-cased)."""

from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.enums import OnboardingStatus
from app.models.geography import District, State, Tehsil, Village, VillageAlias
from app.repositories.geography_repository import GeographyRepository, VillageFilters
from app.schemas.seed import VillageSeed
from app.schemas.villages import (
    AdminUnitOut,
    AliasOut,
    PublishedVersionOut,
    VillageCreate,
    VillageDetail,
    VillageSummary,
    VillageUpdate,
)
from app.services.audit_service import AuditService, RequestContext


def _summary_fields(v: Village) -> dict[str, Any]:
    t = v.tehsil
    d = t.district
    s = d.state
    return {
        "village_id": v.village_code,
        "name": v.name,
        "country": s.country,
        "state": AdminUnitOut(code=s.code, name=s.name),
        "district": AdminUnitOut(code=d.code, name=d.name),
        "tehsil": AdminUnitOut(code=t.code, name=t.name),
        "onboarding_status": v.onboarding_status,
        "is_active": v.is_active,
        "has_published_map": v.current_published_version_id is not None,
    }


def to_summary(v: Village) -> VillageSummary:
    return VillageSummary(**_summary_fields(v))


def _audit_snapshot(v: Village) -> dict[str, Any]:
    return {
        "village_code": v.village_code,
        "name": v.name,
        "lgd_code": v.lgd_code,
        "is_active": v.is_active,
        "onboarding_status": v.onboarding_status.value,
        "aliases": sorted(a.alias for a in v.aliases),
    }


class VillageService:
    def __init__(self, session: Session) -> None:
        self._s = session
        self._repo = GeographyRepository(session)
        self._audit = AuditService(session)

    # ---- reads ----
    def list(
        self, filters: VillageFilters, limit: int, offset: int
    ) -> tuple[list[VillageSummary], int]:
        rows, total = self._repo.list_villages(filters, limit, offset)
        return [to_summary(v) for v in rows], total

    def get(self, village_code: str, *, include_inactive: bool = False) -> VillageDetail:
        v = self._get_or_404(village_code, include_inactive=include_inactive)
        return self._detail(v)

    def _get_or_404(
        self, village_code: str, *, include_inactive: bool, for_update: bool = False
    ) -> Village:
        v = self._repo.get_village_by_code(village_code, for_update=for_update)
        if v is None or (not v.is_active and not include_inactive):
            raise NotFoundError(f"Village {village_code!r} not found")
        return v

    def _detail(self, v: Village) -> VillageDetail:
        pv = v.current_published_version
        return VillageDetail(
            **_summary_fields(v),
            lgd_code=v.lgd_code,
            aliases=[AliasOut(alias=a.alias, language=a.language) for a in v.aliases],
            boundary_available=self._repo.has_boundary(v),
            published_map_version=(
                PublishedVersionOut(
                    map_version_id=pv.id,
                    version_number=pv.version_number,
                    published_at=pv.published_at,
                )
                if pv
                else None
            ),
            updated_at=v.updated_at,
        )

    # ---- writes ----
    def create(self, data: VillageCreate, ctx: RequestContext) -> VillageDetail:
        if self._repo.get_village_by_code(data.village_code) is not None:
            raise ConflictError(f"Village {data.village_code!r} already exists")
        village = self.create_from_spec(data, lgd_code=data.lgd_code)
        self._audit.record(
            ctx, "village.create", "village", village.village_code, after=_audit_snapshot(village)
        )
        return self._detail(village)

    def create_from_spec(self, spec: VillageSeed, *, lgd_code: str | None = None) -> Village:
        """Create a village (and any missing hierarchy) in ``pending_map`` with no geometry."""
        tehsil = self._ensure_tehsil(spec)
        village = Village(
            village_code=spec.village_code,
            tehsil_id=tehsil.id,
            name=spec.name,
            lgd_code=lgd_code,
            onboarding_status=OnboardingStatus.PENDING_MAP,
            is_active=True,
        )
        try:
            with self._s.begin_nested():
                self._repo.add(village)
        except IntegrityError as exc:  # concurrent create of the same code
            raise ConflictError(f"Village {spec.village_code!r} already exists") from exc
        for a in spec.aliases:
            village.aliases.append(VillageAlias(alias=a.alias, language=a.language))
        self._s.flush()
        return village

    def update(self, village_code: str, data: VillageUpdate, ctx: RequestContext) -> VillageDetail:
        v = self._get_or_404(village_code, include_inactive=True, for_update=True)
        before = _audit_snapshot(v)
        fields = data.model_fields_set
        if "name" in fields and data.name is not None:
            v.name = data.name
        if "lgd_code" in fields:
            v.lgd_code = data.lgd_code
        if "is_active" in fields and data.is_active is not None:
            v.is_active = data.is_active
        if "aliases" in fields:
            wanted = {a.alias: a for a in data.aliases or []}
            for existing in list(v.aliases):
                if existing.alias not in wanted:
                    v.aliases.remove(existing)
                else:
                    existing.language = wanted.pop(existing.alias).language
            for a in wanted.values():
                v.aliases.append(VillageAlias(alias=a.alias, language=a.language))
        self._s.flush()
        after = _audit_snapshot(v)
        if after != before:
            self._audit.record(
                ctx, "village.update", "village", v.village_code, before=before, after=after
            )
        return self._detail(v)

    def _ensure_tehsil(self, spec: VillageSeed) -> Tehsil:
        state = self._repo.get_state(spec.country, spec.state.code)
        if state is None:
            state = State(country=spec.country, code=spec.state.code, name=spec.state.name)
            self._repo.add(state)
        district = self._repo.get_district(state, spec.district.code)
        if district is None:
            district = District(state_id=state.id, code=spec.district.code, name=spec.district.name)
            self._repo.add(district)
        tehsil = self._repo.get_tehsil(district, spec.tehsil.code)
        if tehsil is None:
            tehsil = Tehsil(district_id=district.id, code=spec.tehsil.code, name=spec.tehsil.name)
            self._repo.add(tehsil)
        return tehsil
