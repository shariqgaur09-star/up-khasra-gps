from typing import Annotated

from fastapi import APIRouter, Depends, Form
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_db,
    get_rate_limiter,
    get_request_context,
    get_settings_dep,
)
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.models.system import User
from app.schemas.auth import CurrentUserOut, TokenResponse
from app.services.audit_service import RequestContext
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/token",
    response_model=TokenResponse,
    summary="Obtain an access token (OAuth2 password flow; username = email)",
    responses={401: {"description": "Invalid credentials"}, 429: {"description": "Rate limited"}},
)
def login(
    username: Annotated[str, Form(min_length=3, max_length=254)],
    password: Annotated[str, Form(min_length=1, max_length=1024)],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    limiter: RateLimiter = Depends(get_rate_limiter),
    ctx: RequestContext = Depends(get_request_context),
) -> TokenResponse:
    limit, window = settings.rate_limit_login
    limiter.hit("login-ip", ctx.ip_address or "unknown-ip", limit, window)
    limiter.hit("login-user", username.strip().lower(), limit, window)
    token = AuthService(db, settings).login(username, password, ctx)
    return TokenResponse(access_token=token.token, expires_in=token.expires_in_s)


@router.get("/me", response_model=CurrentUserOut, summary="The authenticated user")
def me(user: User = Depends(get_current_user)) -> CurrentUserOut:
    return CurrentUserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        roles=sorted(r.name for r in user.roles),
    )
