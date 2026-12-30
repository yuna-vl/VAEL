"""Authentication routes (/auth/login, /auth/logout, /auth/me)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from vael.api.auth import (
    SESSION_COOKIE_NAME,
    create_session_token,
    get_app_settings,
    require_owner,
    verify_owner_credentials,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    """Owner login payload."""

    username: str
    password: str


class AuthStatus(BaseModel):
    """Authenticated owner response."""

    username: str


@router.post("/login", response_model=AuthStatus)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
) -> AuthStatus:
    """Authenticate the owner and set an HTTP-only signed session cookie."""
    settings = get_app_settings(request)
    if not verify_owner_credentials(body.username, body.password, settings):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
        )
    token = create_session_token(body.username, settings)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.vael_session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.vael_cookie_secure,
        path="/",
    )
    return AuthStatus(username=body.username)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    """Clear the owner session cookie."""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


@router.get("/me", response_model=AuthStatus)
async def me(owner: str = Depends(require_owner)) -> AuthStatus:
    """Return the currently authenticated owner."""
    return AuthStatus(username=owner)
