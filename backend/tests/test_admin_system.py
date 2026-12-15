import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import decode_access_token
from app.devtools.synthetic_demo import DemoVillage, build_demo_village
from app.models.enums import RoleName
from app.services.storage import ObjectStorage
from tests.conftest import TEST_PASSWORD, UserFactory

pytestmark = pytest.mark.usefixtures("seeded")


def _me(client: TestClient, headers: dict[str, str]) -> str:
    me: str = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    return me


# ------------------------------------------------------------------ users
def test_user_management_is_super_admin_only(client: TestClient, auth_headers: UserFactory) -> None:
    admin = auth_headers(RoleName.ADMIN)
    assert client.get("/api/v1/admin/users", headers=admin).status_code == 403
    assert (
        client.get("/api/v1/admin/users", headers=auth_headers(RoleName.SUPER_ADMIN)).status_code
        == 200
    )


def test_create_and_update_user(
    client: TestClient, auth_headers: UserFactory, settings: Settings
) -> None:
    root = auth_headers(RoleName.SUPER_ADMIN)
    body = {
        "email": "New.Reviewer@example.test",
        "full_name": "New Reviewer",
        "password": TEST_PASSWORD,
        "roles": ["reviewer"],
    }

    created = client.post("/api/v1/admin/users", json=body, headers=root)

    assert created.status_code == 201, created.text
    user = created.json()
    assert user["email"] == "new.reviewer@example.test" and user["roles"] == ["reviewer"]
    assert client.post("/api/v1/admin/users", json=body, headers=root).status_code == 409
    weak = client.post(
        "/api/v1/admin/users",
        json={**body, "email": "x@example.test", "password": "short"},
        headers=root,
    )
    assert weak.status_code == 422

    login = client.post(
        "/api/v1/auth/token", data={"username": body["email"], "password": TEST_PASSWORD}
    )
    assert login.status_code == 200

    updated = client.patch(
        f"/api/v1/admin/users/{user['id']}",
        json={"roles": ["gis_operator", "reviewer"], "is_active": False},
        headers=root,
    )
    assert updated.status_code == 200
    assert updated.json()["roles"] == ["gis_operator", "reviewer"]
    assert updated.json()["is_active"] is False
    # Deactivation takes effect immediately for an existing token.
    token = login.json()["access_token"]
    assert decode_access_token(settings, token)
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )


def test_super_admin_cannot_lock_themselves_out(
    client: TestClient, auth_headers: UserFactory
) -> None:
    root = auth_headers(RoleName.SUPER_ADMIN)
    me = _me(client, root)
    for body in ({"is_active": False}, {"roles": ["admin"]}):
        resp = client.patch(f"/api/v1/admin/users/{me}", json=body, headers=root)
        assert resp.status_code == 422
    assert (
        client.patch(
            f"/api/v1/admin/users/{uuid.uuid4()}", json={"is_active": True}, headers=root
        ).status_code
        == 404
    )


# ------------------------------------------------------------------ audit
def test_audit_log_listing_and_filters(client: TestClient, auth_headers: UserFactory) -> None:
    admin = auth_headers(RoleName.ADMIN)
    client.put("/api/v1/admin/villages/UP-SRE-DEO-GOPALI", json={"lgd_code": "1"}, headers=admin)

    everything = client.get("/api/v1/admin/audit-logs", headers=admin).json()
    assert everything["total"] >= 3  # seed entries + user creation + update
    filtered = client.get(
        "/api/v1/admin/audit-logs", params={"action": "village.update"}, headers=admin
    ).json()
    assert filtered["total"] == 1
    entry = filtered["items"][0]
    assert entry["entity_id"] == "UP-SRE-DEO-GOPALI"
    assert entry["actor_email"].endswith("@example.test")
    assert entry["before"]["lgd_code"] is None and entry["after"]["lgd_code"] == "1"
    assert (
        client.get("/api/v1/admin/audit-logs", headers=auth_headers(RoleName.REVIEWER)).status_code
        == 403
    )


# ------------------------------------------------------------------ jobs and editor view
@pytest.fixture
def demo(db: Session, settings: Settings, storage: ObjectStorage) -> DemoVillage:
    conn = db.connection()
    assert isinstance(conn, Connection)

    @contextmanager
    def scope() -> Iterator[Session]:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
            s.commit()

    return build_demo_village(db, scope, settings, storage)


def test_map_jobs_and_editor_view(
    client: TestClient, demo: DemoVillage, auth_headers: UserFactory
) -> None:
    staff = auth_headers(RoleName.REVIEWER)
    jobs = client.get(f"/api/v1/admin/maps/{demo.map_version_id}/jobs", headers=staff).json()
    assert [j["job_type"] for j in jobs] == ["georeference", "raster_conversion"]
    assert {j["status"] for j in jobs} == {"succeeded"}

    view = client.get(f"/api/v1/admin/maps/{demo.map_version_id}/view", headers=staff).json()
    assert view["source_crs"] == "EPSG:32644"
    assert view["image"]["url"].endswith(f"/admin/maps/{demo.map_version_id}/preview")
    assert len(view["image"]["coordinates"]) == 4
    west, south, east, north = view["bbox"]
    assert 80.99 < west < east < 81.01 and 0 < south < north < 0.01
    assert client.get(f"/api/v1/admin/maps/{uuid.uuid4()}/view", headers=staff).status_code == 404


# ------------------------------------------------------------------ metrics
def test_metrics_exposed_with_route_templates(client: TestClient, demo: DemoVillage) -> None:
    client.get("/api/v1/khasra/lookup", params={"lat": 0.0085, "lng": 81.0005, "accuracy": 3})
    client.get(f"/api/v1/villages/{demo.village_code}")

    body = client.get("/metrics").text

    assert (
        'khasra_http_requests_total{method="GET",route="/villages/{village_id}",status="200"}'
        in body
    )
    assert 'khasra_lookups_total{status="match"}' in body
    assert demo.village_code not in body  # raw paths never become labels
