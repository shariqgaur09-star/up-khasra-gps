"""Cadastral map upload and map-version management (pipeline STEP 1)."""

import hashlib
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import (
    ConflictError,
    InvalidStateError,
    NotFoundError,
    PayloadTooLargeError,
    UnprocessableError,
    UnsupportedFileError,
)
from app.models.enums import OnboardingStatus, ProcessingStatus, SourceFormat
from app.models.geography import Village
from app.models.maps import MapVersion, VillageMap
from app.models.system import ProcessingJob
from app.repositories.geography_repository import GeographyRepository
from app.repositories.map_repository import JobRepository, MapRepository
from app.services.audit_service import AuditService, RequestContext
from app.services.ingestion.file_validation import (
    SNIFF_BYTES,
    detect_file,
    safe_display_filename,
    validate_shapefile_zip,
)
from app.services.job_service import JobDispatcher, JobService
from app.services.storage import ObjectStorage

logger = structlog.get_logger(__name__)

_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class MapSheetInfo:
    """Provenance of the map sheet. Required when creating a new sheet."""

    village_map_id: uuid.UUID | None = None
    title: str | None = None
    sheet_reference: str | None = None
    source_authority: str | None = None
    source_description: str | None = None


def original_key(
    village_code: str, sheet_id: uuid.UUID, version_id: uuid.UUID, sha256: str, ext: str
) -> str:
    return f"villages/{village_code.lower()}/maps/{sheet_id}/{version_id}/original/{sha256}{ext}"


def derived_key(village_code: str, sheet_id: uuid.UUID, version_id: uuid.UUID, name: str) -> str:
    return f"villages/{village_code.lower()}/maps/{sheet_id}/{version_id}/derived/{name}"


class MapService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        storage: ObjectStorage,
        dispatcher: JobDispatcher | None = None,
    ) -> None:
        self._s = session
        self._settings = settings
        self._storage = storage
        self._geo = GeographyRepository(session)
        self._maps = MapRepository(session)
        self._jobs = JobService(session, dispatcher)
        self._job_repo = JobRepository(session)
        self._audit = AuditService(session)

    # ---- reads ----
    def list_for_village(self, village_code: str) -> list[VillageMap]:
        village = self._village_or_404(village_code)
        return self._maps.list_village_maps(village.id)

    def get_version(self, version_id: uuid.UUID) -> MapVersion:
        version = self._maps.get_version(version_id)
        if version is None:
            raise NotFoundError("Map version not found")
        return version

    # ---- upload ----
    def upload(
        self,
        village_code: str,
        filename: str,
        stream: BinaryIO,
        sheet: MapSheetInfo,
        ctx: RequestContext,
    ) -> tuple[MapVersion, ProcessingJob]:
        # Lock the village row: serialises version numbering and status changes.
        village = self._village_or_404(village_code, for_update=True)

        with tempfile.TemporaryDirectory(prefix="upload-") as tmpdir:
            tmp_path = Path(tmpdir) / "original"
            size, sha256, head = self._spool(stream, tmp_path)
            detected = detect_file(filename, head)
            metadata: dict[str, object] = {}
            if detected.format is SourceFormat.SHAPEFILE_ZIP:
                metadata["zip"] = validate_shapefile_zip(
                    tmp_path,
                    self._settings.max_zip_entries,
                    self._settings.max_zip_uncompressed_bytes,
                )

            duplicate = self._maps.find_version_by_sha256(village.id, sha256)
            if duplicate is not None:
                raise ConflictError(
                    "This exact file was already uploaded for this village",
                    {"map_version_id": str(duplicate.id)},
                )

            village_map = self._get_or_create_sheet(village, sheet, ctx)
            version = MapVersion(
                id=uuid.uuid4(),
                village_map_id=village_map.id,
                version_number=self._maps.next_version_number(village_map.id),
                original_filename=safe_display_filename(filename),
                original_mime_type=detected.mime_type,
                original_size_bytes=size,
                original_sha256=sha256,
                source_format=detected.format,
                source_metadata=metadata or None,
                processing_status=ProcessingStatus.UPLOADED,
                uploaded_by=ctx.actor_id,
            )
            version.original_file_key = original_key(
                village.village_code, village_map.id, version.id, sha256, detected.extension
            )
            # Store before committing the DB row. If the commit later fails, an orphaned
            # object remains (logged) — never a DB row pointing at a missing file.
            self._storage.put_file(version.original_file_key, tmp_path, detected.mime_type)

        self._maps.add(version)
        if village.onboarding_status is OnboardingStatus.PENDING_MAP:
            village.onboarding_status = OnboardingStatus.MAP_UPLOADED
        job = self._jobs.create_processing_job(version, village.id, ctx.actor_id)
        self._audit.record(
            ctx,
            "map.upload",
            "map_version",
            str(version.id),
            after={
                "village_code": village.village_code,
                "village_map_id": str(village_map.id),
                "version_number": version.version_number,
                "filename": version.original_filename,
                "sha256": sha256,
                "size_bytes": size,
                "source_format": detected.format.value,
            },
        )
        logger.info("map_uploaded", map_version_id=str(version.id), village=village.village_code)
        self._jobs.commit_and_dispatch(job)
        return version, job

    def reprocess(self, version_id: uuid.UUID, ctx: RequestContext) -> ProcessingJob:
        version = self._maps.get_version(version_id, for_update=True)
        if version is None:
            raise NotFoundError("Map version not found")
        if self._job_repo.active_for_version(version.id) is not None:
            raise InvalidStateError("A processing job is already queued or running for this map")
        job = self._jobs.create_processing_job(
            version, version.village_map.village_id, ctx.actor_id
        )
        self._audit.record(
            ctx, "map.reprocess", "map_version", str(version.id), after={"job_id": str(job.id)}
        )
        self._jobs.commit_and_dispatch(job)
        return job

    # ---- helpers ----
    def _village_or_404(self, village_code: str, *, for_update: bool = False) -> Village:
        village = self._geo.get_village_by_code(village_code, for_update=for_update)
        if village is None:
            raise NotFoundError(f"Village {village_code!r} not found")
        return village

    def _get_or_create_sheet(
        self, village: Village, sheet: MapSheetInfo, ctx: RequestContext
    ) -> VillageMap:
        if sheet.village_map_id is not None:
            existing = self._maps.get_village_map(sheet.village_map_id, for_update=True)
            if existing is None or existing.village_id != village.id:
                raise NotFoundError("Map sheet not found for this village")
            return existing
        if not sheet.title:
            raise UnprocessableError("A title is required when uploading a new map sheet")
        village_map = VillageMap(
            village_id=village.id,
            title=sheet.title,
            sheet_reference=sheet.sheet_reference,
            source_authority=sheet.source_authority,
            source_description=sheet.source_description,
            created_by=ctx.actor_id,
        )
        self._maps.add(village_map)
        return village_map

    def _spool(self, stream: BinaryIO, dest: Path) -> tuple[int, str, bytes]:
        """Copy the upload to disk, enforcing the size limit and hashing as we go."""
        limit = self._settings.max_upload_bytes
        digest = hashlib.sha256()
        size = 0
        head = b""
        with dest.open("wb") as out:
            while chunk := stream.read(_CHUNK):
                size += len(chunk)
                if size > limit:
                    raise PayloadTooLargeError(f"File exceeds the maximum size of {limit} bytes")
                if len(head) < SNIFF_BYTES:
                    head += chunk[: SNIFF_BYTES - len(head)]
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise UnsupportedFileError("Uploaded file is empty")
        return size, digest.hexdigest(), head
