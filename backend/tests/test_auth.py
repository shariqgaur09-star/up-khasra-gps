import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import create_access_token, hash_password, verify_password
from app.models.enums import RoleName
from app.models.system import AuditLog, User
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.auth_service import AuthService
from tests.conftest import TEST_PASSWORD, UserFactory

pytestmark = pytest.mark.usefixtures("seeded")


def _create(db: Session, settings: Settings, email: str = "op@example.test", **kw: object) -> User:
    return AuthService(db, settings).create_user(
        email, "Operator", TEST_PASSWORD, [RoleName.GIS_OPERATOR], SYSTEM_CONTEXT
    )


def _login(client: TestClient, email: str, password: str) -> Response:
    return client.post("/api/v1/auth/token", data={"username": email, "password": password})


def test_password_hash_roundtrip() -> None:
    h = hash_password(TEST_PASSWORD)
    assert h.startswith("$argon2id$")
    assert verify_password(h, TEST_PASSWORD)
    assert not verify_password(h, "wrong password!")
    assert not verify_password(None, TEST_PASSWORD)


def test_login_returns_token_usable_for_me(
    client: TestClient, db: Session, settings: Settings
) -> None:
    _create(db, settings, "Op@Example.test")

    resp = _login(client, "OP@example.TEST", TEST_PASSWORD)  # emails are case-insensitive

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.access_token_ttl_minutes * 60
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "op@example.test"
    assert me.json()["roles"] == ["gis_operator"]


@pytest.mark.parametrize(
    ("email", "password"),
    [("op@example.test", "wrong-password"), ("nobody@example.test", TEST_PASSWORD)],
)
def test_login_failure_is_generic_and_audited(
    client: TestClient, db: Session, settings: Settings, email: str, password: str
) -> None:
    _create(db, settings)

    resp = _login(client, email, password)

    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Invalid email or password"
    assert resp.headers["WWW-Authenticate"] == "Bearer"
    failures = db.scalars(select(AuditLog).where(AuditLog.action == "auth.login_failed")).all()
    assert len(failures) == 1
    assert "password" not in str(failures[0].after)


def test_inactive_user_cannot_log_in_or_use_token(
    client: TestClient, db: Session, settings: Settings
) -> None:
    user = _create(db, settings)
    token = create_access_token(settings, user.id).token
    user.is_active = False
    db.flush()

    assert _login(client, user.email, TEST_PASSWORD).status_code == 401
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )


@pytest.mark.parametrize(
    "case", ["expired", "bad_signature", "wrong_issuer", "unknown_user", "garbage"]
)
def test_invalid_tokens_rejected(
    client: TestClient, settings: Settings, db: Session, case: str
) -> None:
    user = _create(db, settings)
    now = datetime.now(UTC)
    if case == "expired":
        token = create_access_token(settings, user.id, now=now - timedelta(hours=2)).token
    elif case == "bad_signature":
        token = jwt.encode(
            {
                "sub": str(user.id),
                "iss": settings.jwt_issuer,
                "iat": now,
                "exp": now + timedelta(minutes=5),
                "typ": "access",
            },
            "x" * 40,
            "HS256",
        )
    elif case == "wrong_issuer":
        token = jwt.encode(
            {
                "sub": str(user.id),
                "iss": "someone-else",
                "iat": now,
                "exp": now + timedelta(minutes=5),
                "typ": "access",
            },
            settings.secret_key,
            "HS256",
        )
    elif case == "unknown_user":
        token = create_access_token(settings, uuid.uuid4()).token
    else:
        token = "not-a-jwt"

    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_admin_routes_require_authentication(client: TestClient) -> None:
    for method, path in [
        ("get", "/api/v1/admin/villages"),
        ("post", "/api/v1/admin/villages"),
        ("put", "/api/v1/admin/villages/UP-SRE-DEO-GOPALI"),
        ("post", "/api/v1/admin/maps/upload"),
        ("get", f"/api/v1/admin/jobs/{uuid.uuid4()}"),
        ("get", f"/api/v1/admin/maps/{uuid.uuid4()}"),
    ]:
        resp = getattr(client, method)(path)
        assert resp.status_code == 401, (method, path)


def test_role_enforcement(client: TestClient, auth_headers: UserFactory) -> None:
    reviewer = auth_headers(RoleName.REVIEWER)
    operator = auth_headers(RoleName.GIS_OPERATOR)
    super_admin = auth_headers(RoleName.SUPER_ADMIN)
    body = {"name": "Renamed"}
    path = "/api/v1/admin/villages/UP-SRE-DEO-GOPALI"

    # Staff can read admin listings, but only admins can modify village metadata.
    assert client.get("/api/v1/admin/villages", headers=reviewer).status_code == 200
    assert client.put(path, json=body, headers=reviewer).status_code == 403
    assert client.put(path, json=body, headers=operator).status_code == 403
    assert client.put(path, json=body, headers=super_admin).status_code == 200


def test_user_without_staff_role_is_forbidden(
    client: TestClient, auth_headers: UserFactory
) -> None:
    no_roles = auth_headers()
    assert client.get("/api/v1/admin/villages", headers=no_roles).status_code == 403


def test_login_is_rate_limited(client: TestClient, settings: Settings) -> None:
    limit, _ = settings.rate_limit_login
    statuses = [_login(client, "x@example.test", "wrong").status_code for _ in range(limit + 1)]

    assert statuses[:limit] == [401] * limit
    assert statuses[-1] == 429
    last = _login(client, "x@example.test", "wrong")
    assert int(last.headers["Retry-After"]) >= 1


def test_create_user_rejects_short_password_and_duplicates(db: Session, settings: Settings) -> None:
    svc = AuthService(db, settings)
    with pytest.raises(ValueError, match="at least"):
        svc.create_user("a@example.test", "A", "short", [RoleName.ADMIN], SYSTEM_CONTEXT)
    _create(db, settings, "dup@example.test")
    with pytest.raises(Exception, match="already exists"):
        _create(db, settings, "DUP@example.test")
