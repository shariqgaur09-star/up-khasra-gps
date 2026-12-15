"""Processing-job creation and dispatch.

The ``processing_jobs`` row is the source of truth for job state. Celery is only a
transport; the Celery task id equals the job id.
"""

import uuid
from typing import Any, Protocol

import structlog
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, ServiceUnavailableError
from app.models.enums import JobStatus, JobType
from app.models.maps import MapVersion
from app.models.system import ProcessingJob
from app.repositories.map_repository import JobRepository

logger = structlog.get_logger(__name__)

PROCESS_TASK_NAME = "maps.process_job"
MAPS_QUEUE = "maps"


class JobDispatcher(Protocol):
    def dispatch(self, job_id: uuid.UUID) -> None: ...


class CeleryDispatcher:
    def __init__(self, celery_app: "CeleryLike") -> None:
        self._celery = celery_app

    def dispatch(self, job_id: uuid.UUID) -> None:
        self._celery.send_task(
            PROCESS_TASK_NAME, args=[str(job_id)], task_id=str(job_id), queue=MAPS_QUEUE
        )


class CeleryLike(Protocol):
    def send_task(self, name: str, args: list[str], task_id: str, queue: str) -> object: ...


class JobService:
    def __init__(self, session: Session, dispatcher: JobDispatcher | None = None) -> None:
        self._s = session
        self._repo = JobRepository(session)
        self._dispatcher = dispatcher

    def get(self, job_id: uuid.UUID) -> ProcessingJob:
        job = self._repo.get(job_id)
        if job is None:
            raise NotFoundError("Job not found")
        return job

    def create_processing_job(
        self, version: MapVersion, village_id: uuid.UUID, actor_id: uuid.UUID | None
    ) -> ProcessingJob:
        job_type = (
            JobType.RASTER_CONVERSION
            if version.source_format.is_raster
            else JobType.VECTOR_INSPECTION
        )
        return self.create_job(
            job_type, version, village_id, actor_id, {"source_format": version.source_format.value}
        )

    def create_job(
        self,
        job_type: JobType,
        version: MapVersion,
        village_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        params: dict[str, Any],
    ) -> ProcessingJob:
        job = ProcessingJob(
            id=uuid.uuid4(),
            job_type=job_type,
            status=JobStatus.QUEUED,
            map_version_id=version.id,
            village_id=village_id,
            created_by=actor_id,
            params=params,
        )
        self._repo.add(job)
        return job

    def commit_and_dispatch(self, job: ProcessingJob) -> None:
        """Commit first so the worker can see the job, then enqueue it."""
        if self._dispatcher is None:
            raise RuntimeError("JobService was created without a dispatcher")
        job.celery_task_id = str(job.id)
        self._s.commit()
        try:
            self._dispatcher.dispatch(job.id)
        except Exception as exc:
            logger.error("job_dispatch_failed", job_id=str(job.id), error=str(exc))
            job.status = JobStatus.FAILED
            job.error_message = "Could not enqueue the job; the queue is unavailable. Retry later."
            self._s.commit()
            raise ServiceUnavailableError(
                "Upload stored, but processing could not be queued. Retry processing later.",
                {"job_id": str(job.id), "map_version_id": str(job.map_version_id)},
            ) from exc
