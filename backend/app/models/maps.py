"""Cadastral map sheets, their versions and ground control points."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    ProcessingStatus,
    PublicationStatus,
    SourceFormat,
    TransformationMethod,
    ValidationStatus,
    str_enum,
)

if TYPE_CHECKING:
    from app.models.geography import Village


class VillageMap(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A logical cadastral map sheet for a village (e.g. a revenue map sheet)."""

    __tablename__ = "village_maps"

    village_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("villages.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    sheet_reference: Mapped[str | None] = mapped_column(String(128))
    source_authority: Mapped[str | None] = mapped_column(String(255))
    source_description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    village: Mapped["Village"] = relationship(back_populates="maps")
    versions: Mapped[list["MapVersion"]] = relationship(
        back_populates="village_map", order_by="MapVersion.version_number"
    )


class MapVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One uploaded source file plus everything derived from it.

    ``source_crs`` is NULL for unreferenced scans (JPG/PNG/PDF). It must never be
    defaulted to EPSG:4326; it is set explicitly during georeferencing.
    """

    __tablename__ = "map_versions"
    __table_args__ = (UniqueConstraint("village_map_id", "version_number"),)

    village_map_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("village_maps.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    original_file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    original_mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    original_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    original_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_format: Mapped[SourceFormat] = mapped_column(
        str_enum(SourceFormat, "source_format"), nullable=False
    )
    # Facts read from the file by GDAL/OGR (size, bands, embedded CRS, layers...).
    # An embedded CRS is recorded here but is NOT trusted as `source_crs` until an
    # administrator confirms it during georeferencing.
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    processed_raster_key: Mapped[str | None] = mapped_column(String(512))
    preview_key: Mapped[str | None] = mapped_column(String(512))
    georeferenced_raster_key: Mapped[str | None] = mapped_column(String(512))

    source_crs: Mapped[str | None] = mapped_column(String(64))
    transformation_method: Mapped[TransformationMethod | None] = mapped_column(
        str_enum(TransformationMethod, "transformation_method")
    )
    transformation_params: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    georeference_rmse_m: Mapped[float | None] = mapped_column(Double)
    checkpoint_rmse_m: Mapped[float | None] = mapped_column(Double)

    processing_status: Mapped[ProcessingStatus] = mapped_column(
        str_enum(ProcessingStatus, "processing_status"),
        nullable=False,
        default=ProcessingStatus.UPLOADED,
        server_default=ProcessingStatus.UPLOADED.value,
    )
    validation_status: Mapped[ValidationStatus] = mapped_column(
        str_enum(ValidationStatus, "validation_status"),
        nullable=False,
        default=ValidationStatus.NOT_VALIDATED,
        server_default=ValidationStatus.NOT_VALIDATED.value,
    )
    publication_status: Mapped[PublicationStatus] = mapped_column(
        str_enum(PublicationStatus, "publication_status"),
        nullable=False,
        default=PublicationStatus.DRAFT,
        server_default=PublicationStatus.DRAFT.value,
    )
    validation_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    village_map: Mapped[VillageMap] = relationship(back_populates="versions")
    control_points: Mapped[list["MapControlPoint"]] = relationship(
        back_populates="map_version",
        cascade="all, delete-orphan",
        order_by="[MapControlPoint.is_check_point, MapControlPoint.label, MapControlPoint.id]",
    )

    @property
    def has_processed_raster(self) -> bool:
        return self.processed_raster_key is not None

    @property
    def has_preview(self) -> bool:
        return self.preview_key is not None


class MapControlPoint(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A Ground Control Point (or independent check point) linking image to ground.

    ``pixel_x``/``pixel_y`` are in raster image space (origin top-left, y down).
    ``ground_x``/``ground_y`` are in ``ground_crs`` (e.g. lon/lat for EPSG:4326,
    easting/northing for a UTM zone). Check points are excluded from the fit and used
    to measure independent accuracy.
    """

    __tablename__ = "map_control_points"

    map_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("map_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str | None] = mapped_column(String(64))
    pixel_x: Mapped[float] = mapped_column(Double, nullable=False)
    pixel_y: Mapped[float] = mapped_column(Double, nullable=False)
    ground_x: Mapped[float] = mapped_column(Double, nullable=False)
    ground_y: Mapped[float] = mapped_column(Double, nullable=False)
    ground_crs: Mapped[str] = mapped_column(String(64), nullable=False)
    is_check_point: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    residual_x: Mapped[float | None] = mapped_column(Double)
    residual_y: Mapped[float | None] = mapped_column(Double)
    residual_m: Mapped[float | None] = mapped_column(Double)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    map_version: Mapped[MapVersion] = relationship(back_populates="control_points")
