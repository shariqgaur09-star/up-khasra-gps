import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.enums import JobStatus
from app.models.maps import MapVersion, VillageMap
from app.models.system import ProcessingJob


class MapRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get_village_map(self, map_id: uuid.UUID, *, for_update: bool = False) -> VillageMap | None:
        stmt = select(VillageMap).where(VillageMap.id == map_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return self._s.scalar(stmt)

    def list_village_maps(self, village_id: uuid.UUID) -> list[VillageMap]:
        return list(
            self._s.scalars(
                select(VillageMap)
                .options(selectinload(VillageMap.versions))
                .where(VillageMap.village_id == village_id)
                .order_by(VillageMap.created_at)
            )
        )

    def next_version_number(self, village_map_id: uuid.UUID) -> int:
        current = self._s.scalar(
            select(func.max(MapVersion.version_number)).where(
                MapVersion.village_map_id == village_map_id
            )
        )
        return (current or 0) + 1

    def find_version_by_sha256(self, village_id: uuid.UUID, sha256: str) -> MapVersion | None:
        return self._s.scalar(
            select(MapVersion)
            .join(MapVersion.village_map)
            .where(VillageMap.village_id == village_id, MapVersion.original_sha256 == sha256)
            .limit(1)
        )

    def get_version(self, version_id: uuid.UUID, *, for_update: bool = False) -> MapVersion | None:
        stmt = (
            select(MapVersion)
            .options(selectinload(MapVersion.village_map).selectinload(VillageMap.village))
            .where(MapVersion.id == version_id)
        )
        if for_update:
            stmt = stmt.with_for_update(of=MapVersion).execution_options(populate_existing=True)
        return self._s.scalar(stmt)

    def add(self, obj: VillageMap | MapVersion) -> None:
        self._s.add(obj)
        self._s.flush()


class JobRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, job_id: uuid.UUID, *, for_update: bool = False) -> ProcessingJob | None:
        stmt = select(ProcessingJob).where(ProcessingJob.id == job_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return self._s.scalar(stmt)

    def active_for_version(self, map_version_id: uuid.UUID) -> ProcessingJob | None:
        return self._s.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.map_version_id == map_version_id,
                ProcessingJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            )
            .limit(1)
        )

    def add(self, job: ProcessingJob) -> None:
        self._s.add(job)
        self._s.flush()
