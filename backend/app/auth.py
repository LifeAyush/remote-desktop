import secrets
from typing import Any, List, Optional
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings, get_settings


def token_matches(token: Any, settings: Settings) -> bool:
    if not isinstance(token, str) or not token:
        return False
    # surrogatepass: JSON can carry lone surrogates, which plain UTF-8 refuses to encode.
    return secrets.compare_digest(token.encode("utf-8", "surrogatepass"), settings.API_TOKEN.encode())


def origin_allowed(origin: Optional[str], host: Optional[str], allowed: List[str]) -> bool:
    """Browsers do not apply CORS to WebSockets, so the handshake is checked here.

    Same origin or a configured origin passes. Clients that send no Origin are
    not browsers, and still need the token.
    """
    if origin is None:
        return True
    return origin in allowed or (bool(host) and urlsplit(origin).netloc.lower() == host.lower())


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
        # Only a presented token is a guess. Any web page can make a browser send
        # requests without one, and counting those would let it lock the operator out.
        if scheme.lower() == "bearer" and token:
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
