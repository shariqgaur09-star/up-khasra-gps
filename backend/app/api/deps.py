"""FastAPI dependency providers. Long-lived resources are created once in the app lifespan
and can be replaced in tests via ``app.dependency_overrides``."""

import ipaddress
from collections.abc import Callable, Iterator

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.rate_limit import RateLimiter
from app.core.security import InvalidTokenError, decode_access_token
from app.db.session import session_scope
from app.models.enums import RoleName
from app.models.system import User
from app.repositories.user_repository import UserRepository
from app.services.audit_service import RequestContext
from app.services.health_service import HealthService
from app.services.job_service import JobDispatcher
from app.services.storage import ObjectStorage

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    with session_scope(request.app.state.session_factory) as session:
        yield session


def get_storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.storage
    return storage


def get_dispatcher(request: Request) -> JobDispatcher:
    dispatcher: JobDispatcher = request.app.state.dispatcher
    return dispatcher


def get_rate_limiter(request: Request) -> RateLimiter:
    return RateLimiter(request.app.state.redis)


def get_health_service(request: Request) -> HealthService:
    state = request.app.state
    return HealthService(state.settings, state.session_factory, state.redis, state.storage)


def _client_ip(request: Request) -> str | None:
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:  # e.g. unix sockets or test clients
        return None


def get_request_context(request: Request) -> RequestContext:
    return RequestContext(
        actor_id=None,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        request_id=getattr(request.state, "request_id", None),
    )


def get_current_user(
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> User:
    if not token:
        raise UnauthorizedError("Not authenticated")
    try:
        user_id = decode_access_token(settings, token)
    except InvalidTokenError as exc:
        raise UnauthorizedError("Invalid or expired token") from exc
    user = UserRepository(db).get(user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Invalid or expired token")
    return user


def require_roles(*allowed: RoleName) -> Callable[..., User]:
    """Allow users holding any of ``allowed``. ``super_admin`` is always allowed."""
    allowed_names = {r.value for r in allowed} | {RoleName.SUPER_ADMIN.value}

    def dependency(user: User = Depends(get_current_user)) -> User:
        if not allowed_names & {r.name for r in user.roles}:
            raise ForbiddenError("You do not have permission to perform this action")
        return user

    return dependency


def get_actor_context(
    user: User = Depends(get_current_user),
    ctx: RequestContext = Depends(get_request_context),
) -> RequestContext:
    return ctx.with_actor(user.id)


STAFF_ROLES = (RoleName.ADMIN, RoleName.GIS_OPERATOR, RoleName.REVIEWER)
require_staff = require_roles(*STAFF_ROLES)
require_admin = require_roles(RoleName.ADMIN)
require_map_editor = require_roles(RoleName.ADMIN, RoleName.GIS_OPERATOR)
