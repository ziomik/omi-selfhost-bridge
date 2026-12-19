"""Shared-secret authentication for webhooks and the read API."""

from __future__ import annotations

import hmac
from urllib.parse import parse_qs

from fastapi import HTTPException, Request

from .config import Settings


def _split_token_and_uid(raw: str) -> tuple[str, str | None]:
    """Split ``TOKEN?uid=XYZ`` into ``(TOKEN, "XYZ")``.

    If the webhook URL configured in Omi already contains a query string
    (``...?token=SECRET``), the sender may append its own parameters with a
    second ``?`` instead of ``&``. The server then sees
    ``token="SECRET?uid=XYZ"``. This was observed in practice (it is not in the
    official docs); handling it keeps both the token check and the uid correct.
    """
    token, _, rest = raw.partition("?")
    uid = None
    if rest:
        values = parse_qs(rest).get("uid")
        uid = values[0] if values else None
    return token, uid


def extract_credentials(request: Request) -> tuple[str, str | None]:
    """Return ``(token, uid_hint)`` from the query string or headers."""
    raw = request.query_params.get("token", "")
    token, uid_hint = _split_token_and_uid(raw)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        else:
            token = request.headers.get("x-api-token", "").strip()
    return token, uid_hint


def token_matches(presented: str, expected: str) -> bool:
    return hmac.compare_digest(presented.encode(), expected.encode())


def check_startup_config(settings: Settings) -> None:
    """Fail closed: refuse to run an unauthenticated API by accident."""
    if not settings.api_token and not settings.allow_insecure_no_token:
        raise RuntimeError(
            "API_TOKEN is not set. Set it in .env (see .env.example) or, for local "
            "experiments only, set ALLOW_INSECURE_NO_TOKEN=true."
        )


def _settings(request: Request) -> Settings:
    """The Settings instance the app was created with (not the environment's)."""
    return request.app.state.settings


async def require_auth(request: Request) -> str | None:
    """FastAPI dependency. Returns the uid hint recovered from the token, if any."""
    settings = _settings(request)
    token, uid_hint = extract_credentials(request)
    if settings.api_token:
        if not token or not token_matches(token, settings.api_token):
            raise HTTPException(status_code=401, detail="Invalid or missing token")
    elif not settings.allow_insecure_no_token:
        raise HTTPException(status_code=503, detail="Server not configured")
    return uid_hint


def resolve_uid(request: Request, uid_hint: str | None) -> str | None:
    """Pick the Omi user id and enforce ALLOWED_UIDS if configured."""
    uid = request.query_params.get("uid") or uid_hint
    allowed = _settings(request).allowed_uid_set
    if allowed and uid not in allowed:
        raise HTTPException(status_code=403, detail="uid not allowed")
    return uid
