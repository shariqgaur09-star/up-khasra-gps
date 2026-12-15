"""Prometheus metrics. Served at ``/metrics`` on the API port only (nginx proxies
``/api/`` alone, so metrics are not public); scrape it from the internal network."""

import time

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUESTS = Counter("khasra_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram(
    "khasra_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
LOOKUPS = Counter("khasra_lookups_total", "GPS lookups by result status", ["status"])


class MetricsMiddleware:
    """Pure ASGI middleware: the router writes the matched route into the shared
    ``scope``, so route *templates* (bounded cardinality) are available afterwards.
    Templates are relative to the ``/api/v1`` router, e.g. ``/villages/{village_id}``."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            template = getattr(scope.get("route"), "path", "unmatched")
            method = scope.get("method", "")
            REQUESTS.labels(method, template, str(status)).inc()
            LATENCY.labels(method, template).observe(time.perf_counter() - start)


def metrics_endpoint() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
