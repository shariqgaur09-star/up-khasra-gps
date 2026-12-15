"""Village metadata API contract. The public ``village_id`` is the village code."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import OnboardingStatus
from app.schemas.seed import AdminUnit, AliasSeed, VillageSeed


class AdminUnitOut(BaseModel):
    code: str
    name: str


class AliasOut(BaseModel):
    alias: str
    language: str | None


class PublishedVersionOut(BaseModel):
    map_version_id: uuid.UUID
    version_number: int
    published_at: datetime | None


class VillageSummary(BaseModel):
    village_id: str = Field(
        description="Public village code: <STATE>-<DISTRICT>-<TEHSIL>-<VILLAGE>"
    )
    name: str
    country: str
    state: AdminUnitOut
    district: AdminUnitOut
    tehsil: AdminUnitOut
    onboarding_status: OnboardingStatus
    is_active: bool
    has_published_map: bool


class VillageDetail(VillageSummary):
    lgd_code: str | None
    aliases: list[AliasOut]
    boundary_available: bool
    published_map_version: PublishedVersionOut | None
    updated_at: datetime


class VillageCreate(VillageSeed):
    """Create village metadata. The admin hierarchy is created if it does not exist."""

    lgd_code: str | None = Field(default=None, max_length=16, pattern=r"^[0-9]+$")


class VillageUpdate(BaseModel):
    """Partial update. ``aliases`` replaces the full alias list when provided.

    Onboarding status is driven by the map workflow and cannot be set directly;
    use ``is_active`` to suspend a village from public use.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=128)
    lgd_code: str | None = Field(default=None, max_length=16, pattern=r"^[0-9]+$")
    aliases: list[AliasSeed] | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "VillageUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        if "is_active" in self.model_fields_set and self.is_active is None:
            raise ValueError("is_active cannot be null")
        return self


__all__ = [
    "AdminUnit",
    "AdminUnitOut",
    "AliasOut",
    "PublishedVersionOut",
    "VillageCreate",
    "VillageDetail",
    "VillageSummary",
    "VillageUpdate",
]
