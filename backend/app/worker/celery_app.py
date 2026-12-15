"""Celery application. Run with: ``celery -A app.worker.celery_app worker -Q maps``."""

from celery import Celery

from app.core.config import Settings, get_settings
from app.services.job_service import MAPS_QUEUE


def create_celery(settings: Settings) -> Celery:
    app = Celery("up_khasra_gps", broker=str(settings.redis_url), include=["app.worker.tasks"])
    app.conf.update(
        task_default_queue=MAPS_QUEUE,
        task_serializer="json",
        accept_content=["json"],
        # Job state lives in processing_jobs; Celery results are not needed.
        task_ignore_result=True,
        # Re-deliver if a worker dies mid-task; tasks are idempotent per job id.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=settings.gdal_timeout_s * 3,
        task_time_limit=settings.gdal_timeout_s * 3 + 60,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": settings.gdal_timeout_s * 4},
        worker_hijack_root_logger=False,
    )
    return app


celery_app = create_celery(get_settings())
