import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.system import AuditLog, User


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, user_id: uuid.UUID) -> User | None:
        return self._s.scalar(
            select(User).options(selectinload(User.roles)).where(User.id == user_id)
        )

    def get_by_email(self, email: str) -> User | None:
        return self._s.scalar(
            select(User).options(selectinload(User.roles)).where(User.email == email.lower())
        )

    def add(self, user: User) -> None:
        self._s.add(user)
        self._s.flush()


class AuditRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, entry: AuditLog) -> None:
        self._s.add(entry)
        self._s.flush()
