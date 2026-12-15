"""Administration of staff users and roles, and read access to the audit log."""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import NotFoundError, UnprocessableError
from app.models.enums import RoleName
from app.models.system import AuditLog, User
from app.repositories.geography_repository import RoleRepository
from app.services.audit_service import AuditService, RequestContext


def user_out(u: User) -> dict[str, Any]:
    return {
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "roles": sorted(r.name for r in u.roles),
        "is_active": u.is_active,
        "last_login_at": u.last_login_at,
        "created_at": u.created_at,
    }


class UserAdminService:
    def __init__(self, session: Session) -> None:
        self._s = session
        self._roles = RoleRepository(session)
        self._audit = AuditService(session)

    def all_users(self) -> list[User]:
        return list(
            self._s.scalars(select(User).options(selectinload(User.roles)).order_by(User.email))
        )

    def update(
        self,
        user_id: uuid.UUID,
        roles: list[RoleName] | None,
        is_active: bool | None,
        ctx: RequestContext,
    ) -> User:
        user = self._s.scalar(
            select(User)
            .options(selectinload(User.roles))
            .where(User.id == user_id)
            .with_for_update()
        )
        if user is None:
            raise NotFoundError("User not found")
        before = user_out(user)
        # Self-lockout protection: an administrator cannot demote or disable themselves.
        demoting = is_active is False or (roles is not None and RoleName.SUPER_ADMIN not in roles)
        if user.id == ctx.actor_id and demoting:
            raise UnprocessableError(
                "You cannot remove your own super_admin role or deactivate yourself"
            )
        if roles is not None:
            rows = []
            for name in dict.fromkeys(roles):
                role = self._roles.get_by_name(name.value)
                if role is None:
                    raise UnprocessableError(f"Unknown role {name.value!r}")
                rows.append(role)
            user.roles = rows
        if is_active is not None:
            user.is_active = is_active
        self._s.flush()
        after = user_out(user)
        self._audit.record(
            ctx,
            "user.update",
            "user",
            str(user.id),
            before={"roles": before["roles"], "is_active": before["is_active"]},
            after={"roles": after["roles"], "is_active": after["is_active"]},
        )
        return user


class AuditQueryService:
    def __init__(self, session: Session) -> None:
        self._s = session

    def search(
        self,
        limit: int,
        offset: int,
        entity_type: str | None = None,
        entity_id: str | None = None,
        action: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        stmt = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.actor_user_id)
        if entity_type:
            stmt = stmt.where(AuditLog.entity_type == entity_type)
        if entity_id:
            stmt = stmt.where(AuditLog.entity_id == entity_id)
        if action:
            stmt = stmt.where(AuditLog.action.startswith(action))
        total = self._s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self._s.execute(stmt.order_by(AuditLog.id.desc()).limit(limit).offset(offset))
        items = [
            {
                "id": log.id,
                "occurred_at": log.occurred_at,
                "actor_email": email,
                "action": log.action,
                "entity_type": log.entity_type,
                "entity_id": log.entity_id,
                "before": log.before,
                "after": log.after,
                "ip_address": str(log.ip_address) if log.ip_address else None,
                "request_id": log.request_id,
            }
            for log, email in rows
        ]
        return items, total
