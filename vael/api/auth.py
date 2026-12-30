"""Owner session authentication using HMAC-SHA256 signed HTTP-only cookies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Cookie, HTTPException, Request, status

from vael.core.config import Settings, get_settings

SESSION_COOKIE_NAME = "vael_session"


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _sign(payload_b64: str, secret_key: str) -> str:
    digest = hmac.new(
        secret_key.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _b64encode(digest)


def verify_owner_credentials(
    username: str,
    password: str,
    settings: Settings,
) -> bool:
    """Verify owner credentials in constant time; fail closed if unconfigured."""
    if not settings.vael_owner_password or not settings.vael_secret_key:
        return False
    user_ok = hmac.compare_digest(username, settings.vael_owner_username)
    pass_ok = hmac.compare_digest(password, settings.vael_owner_password)
    return user_ok and pass_ok


def create_session_token(username: str, settings: Settings) -> str:
    """Create a signed session token with expiration."""
    if not settings.vael_secret_key:
        raise RuntimeError("VAEL_SECRET_KEY must be configured.")
    payload = {
        "sub": username,
        "exp": int(time.time()) + settings.vael_session_ttl_seconds,
    }
    payload_b64 = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _sign(payload_b64, settings.vael_secret_key)
    return f"{payload_b64}.{sig}"


def verify_session_token(token: str, settings: Settings) -> str | None:
    """Verify signature and expiration; return username or None."""
    if not settings.vael_secret_key or "." not in token:
        return None
    payload_b64, sig = token.split(".", 1)
    expected_sig = _sign(payload_b64, settings.vael_secret_key)
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    sub = payload.get("sub")
    if not isinstance(exp, int) or not isinstance(sub, str):
        return None
    if exp < int(time.time()):
        return None
    return sub


def get_app_settings(request: Request) -> Settings:
    """Retrieve Settings attached to app state or fallback to global settings."""
    return getattr(request.app.state, "settings", None) or get_settings()


async def require_owner(
    request: Request,
    vael_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> str:
    """FastAPI dependency enforcing an authenticated owner session."""
    if not vael_session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    settings = get_app_settings(request)
    username = verify_session_token(vael_session, settings)
    if username is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session.",
        )
    return username
