"""FastAPI application: Omi webhook receiver + small read API."""

from __future__ import annotations

import logging
import math
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request

from . import API_VERSION, __version__
from .auth import check_startup_config, require_auth, resolve_uid
from .config import Settings, get_settings
from .db import Database
from .limits import BodyLimitMiddleware
from .payloads import (
    MAX_ID_CHARS,
    PayloadTooLarge,
    conversation_from_payload,
    daily_summary_from_payload,
    segments_from_payload,
)
from .sessions import flusher_loop

log = logging.getLogger(__name__)

MAX_LIMIT_WITH_TRANSCRIPT = 100
MAX_LIMIT_WITH_SEGMENTS = 50

Uid = Annotated[str | None, Depends(require_auth)]


def _parse_since(value: str | None) -> float | None:
    """``updated_since`` accepts epoch seconds or an ISO 8601 timestamp (naive = UTC)."""
    if value is None or not value.strip():
        return None
    try:
        number = float(value)
    except ValueError:
        number = None
    if number is not None:
        if not math.isfinite(number) or number < 0:
            raise HTTPException(
                status_code=422, detail="updated_since must be a finite, non-negative time"
            )
        return number
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(
            status_code=422, detail="updated_since must be epoch seconds or ISO 8601"
        ) from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    check_startup_config(settings)
    db = Database(settings.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        import asyncio

        await db.init()
        task = asyncio.create_task(flusher_loop(db, settings))
        try:
            yield
        finally:
            task.cancel()

    # The interactive docs and the schema are unauthenticated by FastAPI's
    # default, so they are switched off: every route here needs the token.
    app = FastAPI(
        title="omi-selfhost-bridge",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.state.db = db
    app.state.settings = settings

    # ── health (no auth, no data) ────────────────────────────────────────────

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "api_version": API_VERSION}

    # ── Omi webhooks ─────────────────────────────────────────────────────────
    # Each webhook has a GET twin that answers 200 so you can check the URL
    # from a browser or curl. The POST handlers return immediately; storage
    # happens in a background task so Omi is never kept waiting.

    for name in ("conversation", "daily-summary", "transcript"):

        def _ping(name: str = name):
            async def ping(_uid_hint: Uid) -> dict[str, Any]:
                return {"status": "ok", "endpoint": name, "methods": ["POST"]}

            return ping

        app.add_api_route(f"/omi/{name}", _ping(), methods=["GET"])

    async def _json_body(request: Request) -> Any:
        try:
            return await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="Body must be valid JSON") from None

    @app.post("/omi/conversation")
    async def omi_conversation(
        request: Request, background: BackgroundTasks, uid_hint: Uid
    ) -> dict[str, Any]:
        """Conversation-created event (also what older Omi docs call "memory created")."""
        body = await _json_body(request)
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="Expected a JSON object")
        uid = resolve_uid(request, uid_hint)
        try:
            conv = conversation_from_payload(
                body, uid, max_segments=settings.max_segments, max_field=settings.max_field_chars
            )
        except PayloadTooLarge as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from None
        background.add_task(db.upsert_conversation, conv)
        return {"status": "ok", "id": conv["id"]}

    @app.post("/omi/daily-summary")
    async def omi_daily_summary(
        request: Request, background: BackgroundTasks, uid_hint: Uid
    ) -> dict[str, Any]:
        body = await _json_body(request)
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="Expected a JSON object")
        uid = resolve_uid(request, uid_hint)
        summary = daily_summary_from_payload(body, uid, max_field=settings.max_field_chars)
        background.add_task(db.upsert_daily_summary, summary)
        return {"status": "ok", "id": summary["id"]}

    @app.post("/omi/transcript")
    async def omi_transcript(
        request: Request,
        background: BackgroundTasks,
        uid_hint: Uid,
        session_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Real-time transcript segments; buffered until the session goes quiet."""
        body = await _json_body(request)
        uid = resolve_uid(request, uid_hint)
        try:
            segments = segments_from_payload(
                body, max_segments=settings.max_segments, max_field=settings.max_field_chars
            )
        except PayloadTooLarge as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from None
        if not segments:
            return {"status": "ok", "accepted": 0}
        sid = session_id or (body.get("session_id") if isinstance(body, dict) else None)
        sid = str(sid or f"{uid or 'anon'}-default")
        if len(sid) > MAX_ID_CHARS:
            raise HTTPException(status_code=422, detail="session_id too long")
        open_sessions, buffered = await db.session_load(sid)
        if buffered == 0 and open_sessions >= settings.max_realtime_sessions:
            raise HTTPException(status_code=429, detail="Too many open real-time sessions")
        if buffered + len(segments) > settings.max_session_segments:
            raise HTTPException(status_code=429, detail="Real-time session buffer is full")
        background.add_task(db.add_realtime_segments, sid, uid, segments)
        return {"status": "ok", "accepted": len(segments), "session_id": sid}

    # ── read API ─────────────────────────────────────────────────────────────

    @app.get("/api/conversations")
    async def list_conversations(
        _uid_hint: Uid,
        uid: str | None = None,
        q: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        updated_since: str | None = Query(
            default=None, description="Only rows written after this epoch time or ISO timestamp"
        ),
        order: str = Query(default="newest", pattern="^(newest|updated_asc)$"),
        include: str = Query(
            default="", description="Comma list: transcript, segments, received_at"
        ),
    ) -> list[dict[str, Any]]:
        since = _parse_since(updated_since)
        wanted = {part.strip() for part in include.split(",") if part.strip()}
        unknown = wanted - {"transcript", "segments", "received_at"}
        if unknown:
            raise HTTPException(
                status_code=422, detail=f"Unknown include value(s): {', '.join(sorted(unknown))}"
            )
        if "transcript" in wanted and limit > MAX_LIMIT_WITH_TRANSCRIPT:
            raise HTTPException(
                status_code=422,
                detail=f"limit is at most {MAX_LIMIT_WITH_TRANSCRIPT} with include=transcript",
            )
        if "segments" in wanted and limit > MAX_LIMIT_WITH_SEGMENTS:
            raise HTTPException(
                status_code=422,
                detail=f"limit is at most {MAX_LIMIT_WITH_SEGMENTS} with include=segments",
            )
        return await db.list_conversations(
            uid=uid, q=q, limit=limit, offset=offset, updated_since=since, order=order,
            with_transcript="transcript" in wanted, with_received_at="received_at" in wanted,
            with_segments="segments" in wanted,
        )

    @app.get("/api/conversations/{conv_id}")
    async def get_conversation(conv_id: str, _uid_hint: Uid) -> dict[str, Any]:
        conv = await db.get_conversation(conv_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Not found")
        return conv

    @app.get("/api/daily-summaries")
    async def list_daily_summaries(
        _uid_hint: Uid,
        uid: str | None = None,
        limit: int = Query(default=31, ge=1, le=366),
    ) -> list[dict[str, Any]]:
        return await db.list_daily_summaries(uid=uid, limit=limit)

    return app
