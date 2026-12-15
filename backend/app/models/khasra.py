"""Khasra (cadastral plot) polygons and optional attributes."""

import uuid
from datetime import datetime
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import DateTime, Double, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import DigitizationMethod, PlotValidationStatus, str_enum
from app.models.geography import API_SRID


class KhasraPlot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "khasra_plots"
    __table_args__ = (
        Index("ix_khasra_plots_geometry", "geometry", postgresql_using="gist"),
        Index("ix_khasra_plots_village_number", "village_id", "khasra_number_normalized"),
    )

    village_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("villages.id", ondelete="RESTRICT"), nullable=False
    )
    map_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("map_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # As written on the source map (may include Devanagari or suffixes like "123/1").
    khasra_number: Mapped[str] = mapped_column(String(64), nullable=False)
    # Search key (trimmed, case-folded, whitespace-normalised). Duplicates are a
    # validation error rather than a DB constraint; see docs/DATABASE.md.
    khasra_number_normalized: Mapped[str] = mapped_column(String(64), nullable=False)
    geometry: Mapped[Any] = mapped_column(
        Geometry("MULTIPOLYGON", srid=API_SRID, spatial_index=False), nullable=False
    )
    # Computed in a projected CRS (metres), never from degrees.
    area_sq_m: Mapped[float | None] = mapped_column(Double)
    digitization_method: Mapped[DigitizationMethod] = mapped_column(
        str_enum(DigitizationMethod, "digitization_method"), nullable=False
    )
    validation_status: Mapped[PlotValidationStatus] = mapped_column(
        str_enum(PlotValidationStatus, "plot_validation_status"),
        nullable=False,
        default=PlotValidationStatus.UNVERIFIED,
        server_default=PlotValidationStatus.UNVERIFIED.value,
    )
    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    attributes: Mapped[list["KhasraAttribute"]] = relationship(
        back_populates="plot", cascade="all, delete-orphan"
    )


class KhasraAttribute(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "khasra_attributes"
    __table_args__ = (UniqueConstraint("plot_id", "key"),)

    plot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("khasra_plots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    source: Mapped[str | None] = mapped_column(String(255))

    plot: Mapped[KhasraPlot] = relationship(back_populates="attributes")
