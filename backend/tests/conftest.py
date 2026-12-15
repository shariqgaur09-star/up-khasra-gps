"""Test infrastructure.

Tests run against a real PostgreSQL/PostGIS server (spatial behaviour cannot be
faithfully mocked). Each test session creates a throw-away database, migrates it
with Alembic, and wraps every test in a transaction that is rolled back.

Environment:
  TEST_DATABASE_URL  e.g. postgresql+psycopg://user:pw@db:5432/khasra_test
  TEST_REDIS_URL     e.g. redis://redis:6379/15
"""

import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import redis
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_dispatcher
from app.core.config import Settings
from app.core.security import create_access_token
from app.main import create_app
from app.models.enums import RoleName
from app.services.audit_service import SYSTEM_CONTEXT
from app.services.auth_service import AuthService
from app.services.seed_service import SeedService, load_seed_file
from app.services.storage import ObjectStorage

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.exit(f"{name} must be set to run the backend test-suite", returncode=2)
    return value


def create_scratch_database(base_url: str, name: str) -> str:
    """(Re)create an empty database on the same server and return its URL."""
    url = make_url(base_url)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return url.set(database=name).render_as_string(hide_password=False)


def drop_database(base_url: str, name: str) -> None:
    url = make_url(base_url)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def alembic_config(database_url: str) -> Config:
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def base_database_url() -> str:
    return _require_env("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def database_url(base_database_url: str) -> Iterator[str]:
    name = f"khasra_test_{uuid.uuid4().hex[:8]}"
    url = create_scratch_database(base_database_url, name)
    command.upgrade(alembic_config(url), "head")
    yield url
    drop_database(base_database_url, name)


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    eng = create_engine(database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    """Session whose changes (including commits) are rolled back after the test."""
    conn = engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        environment="test",
        database_url=database_url,
        redis_url=_require_env("TEST_REDIS_URL"),
        health_check_timeout_s=1.0,
        storage_backend="local",
        local_storage_path=str(tmp_path / "storage"),
    )


@pytest.fixture
def redis_client(settings: Settings) -> Iterator[redis.Redis]:
    client = redis.Redis.from_url(str(settings.redis_url))
    client.flushdb()  # test-only Redis DB: isolates rate-limit counters between tests
    yield client
    client.close()


class FakeDispatcher:
    """Records dispatched job ids instead of sending them to Celery."""

    def __init__(self) -> None:
        self.dispatched: list[uuid.UUID] = []
        self.fail = False

    def dispatch(self, job_id: uuid.UUID) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.dispatched.append(job_id)


@pytest.fixture
def dispatcher() -> FakeDispatcher:
    return FakeDispatcher()


@pytest.fixture
def app(
    settings: Settings, db: Session, dispatcher: FakeDispatcher, redis_client: redis.Redis
) -> FastAPI:
    application = create_app(settings)

    def _db() -> Iterator[Session]:
        # Share the test transaction so API writes are visible to the test and rolled back.
        yield db

    application.dependency_overrides[get_db] = _db
    application.dependency_overrides[get_dispatcher] = lambda: dispatcher
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def storage(client: TestClient) -> ObjectStorage:
    app_storage: ObjectStorage = client.app.state.storage  # type: ignore[attr-defined]
    return app_storage


@pytest.fixture
def seeded(db: Session) -> None:
    """Roles + the two initial (metadata-only) villages."""
    SeedService(db).apply(load_seed_file())


UserFactory = Callable[..., dict[str, str]]


@pytest.fixture
def auth_headers(db: Session, settings: Settings, seeded: None) -> UserFactory:
    """Create a user with the given roles and return Authorization headers."""

    def make(*roles: RoleName, active: bool = True) -> dict[str, str]:
        user = AuthService(db, settings).create_user(
            f"{uuid.uuid4().hex[:10]}@example.test",
            "Test User",
            TEST_PASSWORD,
            list(roles),
            SYSTEM_CONTEXT,
        )
        user.is_active = active
        db.flush()
        token = create_access_token(settings, user.id)
        return {"Authorization": f"Bearer {token.token}"}

    return make


TEST_PASSWORD = "correct horse battery staple"
