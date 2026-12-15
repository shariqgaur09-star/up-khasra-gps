import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from app.models.enums import (
    JobStatus,
    JobType,
    ProcessingStatus,
    PublicationStatus,
    SourceFormat,
    ValidationStatus,
)
from app.schemas.common import ORMModel


class JobOut(ORMModel):
    id: uuid.UUID
    job_type: JobType
    status: JobStatus
    progress: int
    map_version_id: uuid.UUID | None
    result: dict[str, Any] | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class MapVersionOut(ORMModel):
    id: uuid.UUID = Field(description="Map version id; used as {map_id} in admin map APIs")
    village_map_id: uuid.UUID
    version_number: int
    original_filename: str
    original_mime_type: str
    original_size_bytes: int
    original_sha256: str
    source_format: SourceFormat
    source_metadata: dict[str, Any] | None
    source_crs: str | None = Field(
        description="Confirmed source CRS. Null until confirmed during georeferencing; "
        "an embedded CRS detected in the file is reported in source_metadata only."
    )
    processing_status: ProcessingStatus
    validation_status: ValidationStatus
    publication_status: PublicationStatus
    has_processed_raster: bool
    has_preview: bool
    created_at: datetime


class VillageMapOut(ORMModel):
    id: uuid.UUID
    title: str
    sheet_reference: str | None
    source_authority: str | None
    source_description: str | None
    versions: list[MapVersionOut]


class MapUploadResponse(ORMModel):
    map_version: MapVersionOut
    job: JobOut
