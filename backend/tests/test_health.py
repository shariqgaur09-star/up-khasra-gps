from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_readiness_reports_all_dependencies_ok(client: TestClient) -> None:
    resp = client.get("/api/v1/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["environment"] == "test"
    assert set(body["checks"]) == {"database", "postgis", "redis", "storage"}
    assert all(c["status"] == "ok" for c in body["checks"].values())
    assert body["checks"]["postgis"]["detail"].startswith("PostGIS 3.")


def test_readiness_returns_503_when_a_dependency_is_down(settings: Settings) -> None:
    # Port 1 on localhost is never a Redis server: a real connection failure.
    broken = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    with TestClient(create_app(broken)) as c:
        resp = c.get("/api/v1/health")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["redis"]["status"] == "error"
    assert body["checks"]["database"]["status"] == "ok"
    # Failure detail must not leak hosts or credentials.
    assert "127.0.0.1" not in (body["checks"]["redis"]["detail"] or "")


def test_liveness(client: TestClient) -> None:
    resp = client.get("/api/v1/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_request_id_is_generated_and_echoed(client: TestClient) -> None:
    generated = client.get("/api/v1/health/live").headers["X-Request-ID"]
    assert len(generated) == 32

    echoed = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-123"})
    assert echoed.headers["X-Request-ID"] == "abc-123"


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    resp = client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "req-1"})

    assert resp.status_code == 404
    assert resp.json() == {
        "error": {
            "code": "not_found",
            "message": "Not Found",
            "details": None,
            "request_id": "req-1",
        }
    }


def test_openapi_is_published(client: TestClient) -> None:
    resp = client.get("/api/openapi.json")
    assert resp.status_code == 200
    assert "/api/v1/health" in resp.json()["paths"]
