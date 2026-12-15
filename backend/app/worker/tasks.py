import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from typing import Any

from celery.signals import worker_process_init
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import build_engine, build_session_factory, session_scope
from app.services.ingestion.processing import MapProcessingService
from app.services.job_service import PROCESS_TASK_NAME
from app.services.storage import build_storage
from app.worker.celery_app import celery_app


@worker_process_init.connect
def _init_worker_process(**_: Any) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)


@cache
def _session_factory() -> sessionmaker[Session]:
    # Created lazily inside each worker process (never shared across fork).
    return build_session_factory(build_engine(get_settings()))


@cache
def _processing_service() -> MapProcessingService:
    settings = get_settings()

    @contextmanager
    def scope() -> Iterator[Session]:
        with session_scope(_session_factory()) as s:
            yield s

    return MapProcessingService(scope, build_storage(settings), settings)


@celery_app.task(name=PROCESS_TASK_NAME, bind=True)
def process_job(self: Any, job_id: str) -> None:
    redelivered = bool((self.request.delivery_info or {}).get("redelivered"))
    _processing_service().run(uuid.UUID(job_id), redelivered=redelivered)
