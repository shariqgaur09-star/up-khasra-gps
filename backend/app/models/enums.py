"""Status vocabularies. Stored as VARCHAR + CHECK constraint (see db docs)."""

from enum import StrEnum

from sqlalchemy import Enum as SAEnum


class OnboardingStatus(StrEnum):
    PENDING_MAP = "pending_map"
    MAP_UPLOADED = "map_uploaded"
    GEOREFERENCING = "georeferencing"
    DIGITIZING = "digitizing"
    VALIDATING = "validating"
    PUBLISHED = "published"
    SUSPENDED = "suspended"


class ProcessingStatus(StrEnum):
    UPLOADED = "uploaded"
    CONVERTING = "converting"
    CONVERTED = "converted"
    GEOREFERENCED = "georeferenced"
    DIGITIZED = "digitized"
    FAILED = "failed"


class ValidationStatus(StrEnum):
    NOT_VALIDATED = "not_validated"
    VALID = "valid"
    WARNINGS = "warnings"
    INVALID = "invalid"


class PublicationStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"


class TransformationMethod(StrEnum):
    AFFINE = "affine"
    # The file's own georeferencing (GeoTIFF/GeoPDF), explicitly confirmed by an administrator.
    EMBEDDED = "embedded"


class SourceFormat(StrEnum):
    """Format of an uploaded original, determined from file content (magic bytes)."""

    PDF = "pdf"
    JPEG = "jpeg"
    PNG = "png"
    TIFF = "tiff"  # may or may not carry GeoTIFF georeferencing; detected by the worker
    GEOJSON = "geojson"
    SHAPEFILE_ZIP = "shapefile_zip"

    @property
    def is_raster(self) -> bool:
        return self in {SourceFormat.PDF, SourceFormat.JPEG, SourceFormat.PNG, SourceFormat.TIFF}


class JobType(StrEnum):
    RASTER_CONVERSION = "raster_conversion"
    VECTOR_INSPECTION = "vector_inspection"
    GEOREFERENCE = "georeference"
    PLOT_IMPORT = "plot_import"
    PLOT_EXTRACTION = "plot_extraction"
    BHUNAKSHA_SYNC = "bhunaksha_sync"


class DigitizationMethod(StrEnum):
    MANUAL = "manual"
    OCR_ASSISTED = "ocr_assisted"
    IMPORTED = "imported"
    AUTO_EXTRACTED = "auto_extracted"


class SyncStatus(StrEnum):
    ACTIVE = "active"
    DONE = "done"
    FAILED = "failed"


class PlotValidationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    INVALID = "invalid"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RoleName(StrEnum):
    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    GIS_OPERATOR = "gis_operator"
    REVIEWER = "reviewer"


def str_enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    """Non-native enum: VARCHAR column + named CHECK constraint using enum *values*."""
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )
