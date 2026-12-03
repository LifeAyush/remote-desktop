import secrets
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings, get_settings


def token_matches(token: Optional[str], settings: Settings) -> bool:
    return bool(token) and secrets.compare_digest(token.encode(), settings.API_TOKEN.encode())


def require_token(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    limiter = request.app.state.auth_limiter
    ip = request.client.host if request.client else "unknown"
    wait = limiter.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many failed attempts",
            headers={"Retry-After": str(wait)},
        )
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token_matches(token, settings):
        note_failure(request.app, ip, "api")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def note_failure(app, ip: str, where: str) -> None:
    """Count a failed attempt and audit it; the attempt that trips the limit is audited as well."""
    app.state.audit.record("auth.fail", where, "denied", ip)
    if app.state.auth_limiter.record_failure(ip):
        app.state.audit.record("auth.blocked", where, "denied", ip)
