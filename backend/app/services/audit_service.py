"""Append-only audit trail for state-changing operations."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.system import AuditLog
from app.repositories.user_repository import AuditRepository


@dataclass(frozen=True)
class RequestContext:
    """Who did something and from where. ``actor_id`` is None for system actions."""

    actor_id: uuid.UUID | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None

    def with_actor(self, actor_id: uuid.UUID) -> "RequestContext":
        return RequestContext(actor_id, self.ip_address, self.user_agent, self.request_id)


SYSTEM_CONTEXT = RequestContext()


class AuditService:
    def __init__(self, session: Session) -> None:
        self._repo = AuditRepository(session)

    def record(
        self,
        ctx: RequestContext,
        action: str,
        entity_type: str,
        entity_id: str | None,
        *,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> None:
        self._repo.add(
            AuditLog(
                actor_user_id=ctx.actor_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                before=before,
                after=after,
                ip_address=ctx.ip_address,
                user_agent=(ctx.user_agent or "")[:512] or None,
                request_id=ctx.request_id,
            )
        )
