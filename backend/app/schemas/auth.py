import uuid
from typing import Literal

from pydantic import BaseModel


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int


class CurrentUserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    roles: list[str]
