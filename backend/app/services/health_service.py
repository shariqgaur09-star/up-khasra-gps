"""Dependency readiness checks. Each check is isolated so one failure cannot mask another."""

import time
from collections.abc import Callable
from typing import Protocol

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.schemas.health import ComponentHealth, HealthResponse
from app.services.storage import ObjectStorage

logger = structlog.get_logger(__name__)


class Pinger(Protocol):
    def ping(self) -> object: ...


class HealthService:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Session],
        redis_client: Pinger,
        storage: ObjectStorage,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._redis = redis_client
        self._storage = storage

    def check(self) -> HealthResponse:
        checks = {
            "database": self._timed(self._check_database),
            "postgis": self._timed(self._check_postgis),
            "redis": self._timed(self._check_redis),
            "storage": self._timed(self._check_storage),
        }
        overall = "ok" if all(c.status == "ok" for c in checks.values()) else "degraded"
        return HealthResponse(
            status=overall,
            app=self._settings.app_name,
            version=self._settings.app_version,
            environment=self._settings.environment,
            checks=checks,
        )

    def _timed(self, fn: Callable[[], str | None]) -> ComponentHealth:
        start = time.perf_counter()
        try:
            detail = fn()
        except Exception as exc:
            logger.warning("health_check_failed", check=fn.__name__, error=str(exc))
            # Do not leak connection strings/hosts in a public endpoint.
            return ComponentHealth(status="error", detail=type(exc).__name__)
        return ComponentHealth(
            status="ok",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail=detail,
        )

    def _check_database(self) -> str | None:
        with self._session_factory() as session:
            session.execute(text("SELECT 1"))
        return None

    def _check_postgis(self) -> str | None:
        with self._session_factory() as session:
            version = session.execute(text("SELECT postgis_lib_version()")).scalar_one()
        return f"PostGIS {version}"

    def _check_redis(self) -> str | None:
        self._redis.ping()
        return None

    def _check_storage(self) -> str | None:
        return self._storage.check()
