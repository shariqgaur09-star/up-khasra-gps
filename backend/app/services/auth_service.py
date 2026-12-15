"""Authentication and user administration."""

from datetime import UTC, datetime

import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, UnauthorizedError
from app.core.security import (
    MIN_PASSWORD_LENGTH,
    AccessToken,
    create_access_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.models.enums import RoleName
from app.models.system import User
from app.repositories.geography_repository import RoleRepository
from app.repositories.user_repository import UserRepository
from app.services.audit_service import AuditService, RequestContext

logger = structlog.get_logger(__name__)

_INVALID_CREDENTIALS = "Invalid email or password"


class AuthService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self._settings = settings
        self._users = UserRepository(session)
        self._roles = RoleRepository(session)
        self._audit = AuditService(session)

    def login(self, email: str, password: str, ctx: RequestContext) -> AccessToken:
        user = self._users.get_by_email(email)
        # verify_password runs even for unknown users so timing does not reveal existence.
        valid = verify_password(user.password_hash if user else None, password)
        if user is None or not valid or not user.is_active:
            self._audit.record(
                ctx,
                "auth.login_failed",
                "user",
                str(user.id) if user else None,
                after={"email": email.lower()[:254]},
            )
            raise UnauthorizedError(_INVALID_CREDENTIALS)

        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.last_login_at = datetime.now(UTC)
        self._audit.record(ctx.with_actor(user.id), "auth.login", "user", str(user.id))
        return create_access_token(self._settings, user.id)

    def create_user(
        self,
        email: str,
        full_name: str,
        password: str,
        roles: list[RoleName],
        ctx: RequestContext,
    ) -> User:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
        if self._users.get_by_email(email) is not None:
            raise ConflictError("A user with this email already exists")
        role_rows = []
        for name in roles:
            role = self._roles.get_by_name(name.value)
            if role is None:
                raise ValueError(f"Role {name.value!r} does not exist; run the seed first")
            role_rows.append(role)
        user = User(
            email=email.strip().lower(),
            full_name=full_name.strip(),
            password_hash=hash_password(password),
            roles=role_rows,
        )
        self._users.add(user)
        self._audit.record(
            ctx,
            "user.create",
            "user",
            str(user.id),
            after={"email": user.email, "roles": [r.value for r in roles]},
        )
        logger.info("user_created", user_id=str(user.id), roles=[r.value for r in roles])
        return user
