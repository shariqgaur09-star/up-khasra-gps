"""Administrative hierarchy and village metadata."""

import uuid
from typing import TYPE_CHECKING, Any

from geoalchemy2 import Geometry
from sqlalchemy import Boolean, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import OnboardingStatus, str_enum

if TYPE_CHECKING:
    from app.models.maps import MapVersion, VillageMap

# WGS 84 geographic coordinates; API-facing CRS. See docs/ARCHITECTURE.md §7.
API_SRID = 4326


class State(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "states"
    __table_args__ = (UniqueConstraint("country", "code"),)

    country: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    lgd_code: Mapped[str | None] = mapped_column(String(16))

    districts: Mapped[list["District"]] = relationship(back_populates="state")


class District(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "districts"
    __table_args__ = (UniqueConstraint("state_id", "code"),)

    state_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("states.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    lgd_code: Mapped[str | None] = mapped_column(String(16))

    state: Mapped[State] = relationship(back_populates="districts")
    tehsils: Mapped[list["Tehsil"]] = relationship(back_populates="district")


class Tehsil(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tehsils"
    __table_args__ = (UniqueConstraint("district_id", "code"),)

    district_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("districts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    lgd_code: Mapped[str | None] = mapped_column(String(16))

    district: Mapped[District] = relationship(back_populates="tehsils")
    villages: Mapped[list["Village"]] = relationship(back_populates="tehsil")


class Village(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "villages"
    __table_args__ = (
        Index("ix_villages_boundary", "boundary", postgresql_using="gist"),
        Index(
            "ix_villages_published_active",
            "id",
            postgresql_where=text("is_active AND current_published_version_id IS NOT NULL"),
        ),
    )

    village_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    tehsil_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tehsils.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    lgd_code: Mapped[str | None] = mapped_column(String(16))
    # NULL until a validated boundary exists. Never populated with guessed coordinates.
    boundary: Mapped[Any | None] = mapped_column(
        Geometry("MULTIPOLYGON", srid=API_SRID, spatial_index=False), nullable=True
    )
    boundary_source: Mapped[str | None] = mapped_column(String(64))
    onboarding_status: Mapped[OnboardingStatus] = mapped_column(
        str_enum(OnboardingStatus, "onboarding_status"),
        nullable=False,
        default=OnboardingStatus.PENDING_MAP,
        server_default=OnboardingStatus.PENDING_MAP.value,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    current_published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "map_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_villages_current_published_version_id_map_versions",
        )
    )

    tehsil: Mapped[Tehsil] = relationship(back_populates="villages")
    aliases: Mapped[list["VillageAlias"]] = relationship(
        back_populates="village", cascade="all, delete-orphan"
    )
    maps: Mapped[list["VillageMap"]] = relationship(back_populates="village")
    current_published_version: Mapped["MapVersion | None"] = relationship(
        foreign_keys=[current_published_version_id]
    )


class VillageAlias(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "village_aliases"
    __table_args__ = (UniqueConstraint("village_id", "alias"),)

    village_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("villages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alias: Mapped[str] = mapped_column(String(128), nullable=False)
    language: Mapped[str | None] = mapped_column(String(16))

    village: Mapped[Village] = relationship(back_populates="aliases")
