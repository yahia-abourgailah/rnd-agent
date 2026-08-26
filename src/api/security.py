"""API-key authentication for the read/insights API.

Callers send a shared secret as the `X-API-Key` header. Keys are *named*
(`API_KEYS=crm:sk_...,reports:sk_...`) so a single client can be revoked or
rotated without taking the others down, and so a rejected request names who
was refused rather than only that someone was.

If no key is configured the check is skipped — a local-dev convenience.
Production refuses to start in that state; see settings.assert_production_ready.
"""

import hashlib
import logging
import secrets

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from config.settings import settings

logger = logging.getLogger(__name__)

_API_KEY_HEADER = "X-API-Key"

#: Declared as a security scheme rather than a plain header so /docs shows
#: an "Authorize" button. Without it the interactive docs cannot call a
#: single endpoint, which is how they came to be treated as unusable.
#: auto_error=False keeps the 401 body and logging below ours.
_api_key_scheme = APIKeyHeader(name=_API_KEY_HEADER, auto_error=False)

#: Set on request.state so handlers and access logs can name the caller.
CLIENT_ATTRIBUTE = "api_client"

ANONYMOUS = "anonymous"


def _digest(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


def identify(presented: str) -> str | None:
    """Return the client name behind a presented key, or None.

    Every configured credential is compared even after a match, so the time
    taken does not reveal which key matched or how many are configured.
    """
    presented_digest = _digest(presented)
    matched: str | None = None
    for name, key in settings.api_credentials.items():
        if secrets.compare_digest(presented_digest, _digest(key)):
            matched = name
    return matched


def require_api_key(
    request: Request,
    x_api_key: str | None = Security(_api_key_scheme),
) -> None:
    credentials = settings.api_credentials
    if not credentials:
        setattr(request.state, CLIENT_ATTRIBUTE, ANONYMOUS)
        return

    client = identify(x_api_key) if x_api_key else None
    if client is None:
        logger.warning(
            "Rejected request to %s from %s: %s",
            request.url.path,
            request.client.host if request.client else "unknown",
            "no API key" if not x_api_key else "unrecognised API key",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": _API_KEY_HEADER},
        )

    setattr(request.state, CLIENT_ATTRIBUTE, client)
