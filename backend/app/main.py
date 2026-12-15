from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.metrics import MetricsMiddleware, metrics_endpoint
from app.core.middleware import REQUEST_ID_HEADER, RequestIdMiddleware
from app.core.relay_cors import RelayCorsMiddleware
from app.db.session import build_engine, build_session_factory
from app.services.job_service import CeleryDispatcher
from app.services.storage import build_storage
from app.worker.celery_app import create_celery


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = build_engine(settings)
        redis_client = redis.Redis.from_url(
            str(settings.redis_url),
            socket_timeout=settings.health_check_timeout_s,
            socket_connect_timeout=settings.health_check_timeout_s,
        )
        app.state.settings = settings
        app.state.engine = engine
        app.state.session_factory = build_session_factory(engine)
        app.state.redis = redis_client
        app.state.storage = build_storage(settings)
        app.state.dispatcher = CeleryDispatcher(create_celery(settings))
        try:
            yield
        finally:
            redis_client.close()
            engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Informational GPS-based Khasra lookup. Results do not establish legal "
            "ownership or certified land boundaries."
        ),
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
    )
    # Multipart overhead allowance on top of the per-file limit enforced by MapService.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_upload_bytes + 1024 * 1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.add_middleware(RequestIdMiddleware)
    # Outermost: answers relay preflights before the general CORS middleware.
    app.add_middleware(RelayCorsMiddleware, origin=settings.bhunaksha_origin)
    app.add_middleware(MetricsMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router)
    app.add_api_route("/metrics", metrics_endpoint, include_in_schema=False)
    return app
