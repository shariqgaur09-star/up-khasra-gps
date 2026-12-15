"""Pydantic schema for seed/metadata import files (validated before touching the DB)."""

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AdminUnit(_Strict):
    code: str = Field(min_length=1, max_length=16, pattern=r"^[A-Z0-9-]+$")
    name: str = Field(min_length=1, max_length=128)


class AliasSeed(_Strict):
    alias: str = Field(min_length=1, max_length=128)
    language: str | None = Field(default=None, max_length=16)


class VillageSeed(_Strict):
    village_code: str = Field(min_length=3, max_length=64, pattern=r"^[A-Z0-9]+(-[A-Z0-9]+)*$")
    name: str = Field(min_length=1, max_length=128)
    country: str = Field(min_length=1, max_length=64)
    state: AdminUnit
    district: AdminUnit
    tehsil: AdminUnit
    aliases: list[AliasSeed] = []


class RoleSeed(_Strict):
    name: str = Field(min_length=1, max_length=32)
    description: str | None = None


class MetadataSeedFile(BaseModel):
    model_config = ConfigDict(extra="ignore")  # allows a top-level "_comment"

    roles: list[RoleSeed] = []
    villages: list[VillageSeed] = []
