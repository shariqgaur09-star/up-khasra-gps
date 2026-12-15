from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Village
from app.models.enums import RoleName
from app.models.system import AuditLog
from tests.conftest import UserFactory

pytestmark = pytest.mark.usefixtures("seeded")

GOPALI = "UP-SRE-DEO-GOPALI"

NEW_VILLAGE: dict[str, Any] = {
    "village_code": "SYNTHETIC-TEST-VILLAGE-C",
    "name": "Synthetic Test Village C",
    "country": "India",
    "state": {"code": "UP", "name": "Uttar Pradesh"},
    "district": {"code": "SRE", "name": "Saharanpur"},
    "tehsil": {"code": "SYN", "name": "Synthetic Tehsil"},
    "aliases": [{"alias": "SYN-C", "language": "en"}],
}


# ------------------------------------------------------------------ public reads
def test_list_villages_public_and_paginated(client: TestClient) -> None:
    resp = client.get("/api/v1/villages", params={"limit": 1})

    assert resp.status_code == 200
    assert resp.headers["Cache-Control"].startswith("public, max-age=")
    body = resp.json()
    assert body["total"] == 2
    assert body["limit"] == 1 and body["offset"] == 0
    assert [v["village_id"] for v in body["items"]] == [GOPALI]  # ordered by name

    page2 = client.get("/api/v1/villages", params={"limit": 1, "offset": 1}).json()
    assert [v["village_id"] for v in page2["items"]] == ["UP-SRE-DEO-SAKARPUR-MAFI"]


def test_village_summary_shape(client: TestClient) -> None:
    item = client.get("/api/v1/villages").json()["items"][0]
    assert item == {
        "village_id": GOPALI,
        "name": "Gopali",
        "country": "India",
        "state": {"code": "UP", "name": "Uttar Pradesh"},
        "district": {"code": "SRE", "name": "Saharanpur"},
        "tehsil": {"code": "DEO", "name": "Deoband"},
        "onboarding_status": "pending_map",
        "is_active": True,
        "has_published_map": False,
    }


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"q": "sakar"}, ["UP-SRE-DEO-SAKARPUR-MAFI"]),
        ({"q": "GOPALI"}, [GOPALI]),
        ({"q": "%"}, []),  # LIKE wildcards are escaped
        ({"district": "SRE", "tehsil": "DEO"}, [GOPALI, "UP-SRE-DEO-SAKARPUR-MAFI"]),
        ({"tehsil": "NOPE"}, []),
        ({"status": "pending_map"}, [GOPALI, "UP-SRE-DEO-SAKARPUR-MAFI"]),
        ({"published_only": "true"}, []),
    ],
)
def test_list_filters(client: TestClient, params: dict[str, str], expected: list[str]) -> None:
    body = client.get("/api/v1/villages", params=params).json()
    assert [v["village_id"] for v in body["items"]] == expected


def test_alias_search(client: TestClient, auth_headers: UserFactory) -> None:
    admin = auth_headers(RoleName.ADMIN)
    client.put(
        f"/api/v1/admin/villages/{GOPALI}",
        json={"aliases": [{"alias": "गोपाली", "language": "hi"}]},
        headers=admin,
    )

    body = client.get("/api/v1/villages", params={"q": "गोपाली"}).json()
    assert [v["village_id"] for v in body["items"]] == [GOPALI]


def test_get_village_detail(client: TestClient) -> None:
    resp = client.get(f"/api/v1/villages/{GOPALI}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["village_id"] == GOPALI
    assert body["boundary_available"] is False
    assert body["published_map_version"] is None
    assert body["lgd_code"] is None
    assert body["aliases"] == []


@pytest.mark.parametrize(
    ("village_id", "status"), [("UP-NOPE", 404), ("lower-case", 422), ("BAD;ID", 422)]
)
def test_get_village_errors(client: TestClient, village_id: str, status: int) -> None:
    assert client.get(f"/api/v1/villages/{village_id}").status_code == status


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
def test_pagination_validation(client: TestClient, params: dict[str, int]) -> None:
    resp = client.get("/api/v1/villages", params=params)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_inactive_village_hidden_from_public_but_visible_to_admin(
    client: TestClient, auth_headers: UserFactory
) -> None:
    admin = auth_headers(RoleName.ADMIN)
    assert (
        client.put(
            f"/api/v1/admin/villages/{GOPALI}", json={"is_active": False}, headers=admin
        ).status_code
        == 200
    )

    assert client.get(f"/api/v1/villages/{GOPALI}").status_code == 404
    assert client.get("/api/v1/villages").json()["total"] == 1
    admin_list = client.get("/api/v1/admin/villages", headers=admin).json()
    assert admin_list["total"] == 2


# ------------------------------------------------------------------ admin writes
def test_create_village_reuses_hierarchy_and_is_audited(
    client: TestClient, db: Session, auth_headers: UserFactory
) -> None:
    resp = client.post(
        "/api/v1/admin/villages", json=NEW_VILLAGE, headers=auth_headers(RoleName.ADMIN)
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["village_id"] == NEW_VILLAGE["village_code"]
    assert body["onboarding_status"] == "pending_map"
    assert body["boundary_available"] is False
    assert body["district"] == {"code": "SRE", "name": "Saharanpur"}
    assert body["aliases"] == [{"alias": "SYN-C", "language": "en"}]
    # Becomes publicly listed immediately (as pending), with no code change.
    assert client.get(f"/api/v1/villages/{NEW_VILLAGE['village_code']}").status_code == 200

    audit = db.scalars(select(AuditLog).where(AuditLog.action == "village.create")).one()
    assert audit.entity_id == NEW_VILLAGE["village_code"]
    assert audit.actor_user_id is not None
    assert audit.request_id


def test_create_duplicate_village_conflicts(client: TestClient, auth_headers: UserFactory) -> None:
    dup = {**NEW_VILLAGE, "village_code": GOPALI}
    resp = client.post("/api/v1/admin/villages", json=dup, headers=auth_headers(RoleName.ADMIN))
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


@pytest.mark.parametrize(
    "patch",
    [
        {"village_code": "lower"},
        {"name": ""},
        {"state": {"code": "up", "name": "x"}},
        {"lgd_code": "12AB"},
        {"unexpected": 1},
    ],
)
def test_create_village_validation(
    client: TestClient, auth_headers: UserFactory, patch: dict[str, Any]
) -> None:
    resp = client.post(
        "/api/v1/admin/villages",
        json={**NEW_VILLAGE, **patch},
        headers=auth_headers(RoleName.ADMIN),
    )
    assert resp.status_code == 422


def test_update_village_aliases_replace_and_audit(
    client: TestClient, db: Session, auth_headers: UserFactory
) -> None:
    admin = auth_headers(RoleName.ADMIN)
    path = f"/api/v1/admin/villages/{GOPALI}"
    client.put(path, json={"aliases": [{"alias": "A"}, {"alias": "B"}]}, headers=admin)

    resp = client.put(
        path,
        json={"aliases": [{"alias": "B", "language": "en"}], "lgd_code": "123456"},
        headers=admin,
    )

    assert resp.status_code == 200
    assert resp.json()["aliases"] == [{"alias": "B", "language": "en"}]
    assert resp.json()["lgd_code"] == "123456"
    updates = db.scalars(
        select(AuditLog).where(AuditLog.action == "village.update").order_by(AuditLog.id)
    ).all()
    assert len(updates) == 2
    assert updates[-1].before is not None and updates[-1].before["aliases"] == ["A", "B"]
    assert updates[-1].after is not None and updates[-1].after["aliases"] == ["B"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"onboarding_status": "published"},
        {"name": None},
        {"is_active": None},
        {"village_code": "X-Y"},
    ],
)
def test_update_rejects_empty_or_forbidden_fields(
    client: TestClient, auth_headers: UserFactory, body: dict[str, Any]
) -> None:
    resp = client.put(
        f"/api/v1/admin/villages/{GOPALI}", json=body, headers=auth_headers(RoleName.ADMIN)
    )
    assert resp.status_code == 422


def test_update_unknown_village_404(client: TestClient, auth_headers: UserFactory) -> None:
    resp = client.put(
        "/api/v1/admin/villages/UP-NOPE", json={"name": "x"}, headers=auth_headers(RoleName.ADMIN)
    )
    assert resp.status_code == 404


def test_update_does_not_touch_geometry(
    client: TestClient, db: Session, auth_headers: UserFactory
) -> None:
    client.put(
        f"/api/v1/admin/villages/{GOPALI}",
        json={"name": "Gopali"},
        headers=auth_headers(RoleName.ADMIN),
    )
    v = db.scalars(select(Village).where(Village.village_code == GOPALI)).one()
    db.refresh(v)
    assert v.boundary is None
