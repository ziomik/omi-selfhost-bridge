"""Turn buffered real-time transcript segments into stored conversations.

Omi's real-time webhook delivers small batches of segments while a live session
is running; it does not say when the conversation is over. We buffer segments
per ``session_id`` (in SQLite, so restarts are safe) and, once a session has
been silent for ``SESSION_SILENCE_TIMEOUT`` seconds, store it as one
conversation.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timezone

from .config import Settings
from .db import Database
from .enrich import enrich_transcript
from .payloads import normalize_action_items, segments_to_text

log = logging.getLogger(__name__)

MIN_TRANSCRIPT_CHARS = 10


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


async def flush_session(db: Database, settings: Settings, session_id: str) -> str | None:
    """Store one buffered session as a conversation. Returns the conversation id."""
    segments, uid, last_row_id, first_seen = await db.read_session(session_id)
    if not segments:
        return None

    if all(isinstance(s.get("start"), (int, float)) for s in segments):
        segments.sort(key=lambda s: s["start"])  # stable: keeps arrival order on ties
    transcript = segments_to_text(segments)
    conv_id = f"rt-{session_id}-{int(first_seen)}"
    if len(transcript) < MIN_TRANSCRIPT_CHARS:
        # Too short to be a conversation: drop the buffer, store nothing.
        await db.commit_session_flush_discard(session_id, last_row_id)
        return None

    enriched = await enrich_transcript(settings, transcript)
    has_items = isinstance(enriched.get("action_items"), list)
    conv = {
        "id": conv_id,
        "uid": uid,
        "title": str(enriched.get("title") or ""),
        "overview": str(enriched.get("overview") or ""),
        "emoji": str(enriched.get("emoji") or ""),
        "category": str(enriched.get("category") or "other"),
        "started_at": _iso(first_seen),
        "finished_at": _iso(datetime.now(tz=timezone.utc).timestamp()),
        "duration_seconds": None,
        "transcript_text": transcript,
        "transcript_segments": segments,
        "action_items": normalize_action_items(enriched["action_items"]) if has_items else [],
        "events": [],
        "source": "realtime-session",
        "raw_payload": {"session_id": session_id},
    }
    await db.commit_session_flush(session_id, last_row_id, conv)
    log.info("Flushed session %s -> conversation %s (%d segments)",
             session_id, conv_id, len(segments))
    return conv_id


async def flush_stale_sessions(db: Database, settings: Settings) -> list[str]:
    flushed = []
    for session_id in await db.stale_session_ids(settings.session_silence_timeout):
        try:
            conv_id = await flush_session(db, settings, session_id)
            if conv_id:
                flushed.append(conv_id)
        except Exception:
            log.exception("Failed to flush session %s (will retry)", session_id)
    return flushed


async def flusher_loop(db: Database, settings: Settings) -> None:
    log.info("Session flusher started (silence=%ss)", settings.session_silence_timeout)
    while True:
        await asyncio.sleep(settings.session_flush_interval)
        try:
            await flush_stale_sessions(db, settings)
        except Exception:
            log.exception("Session flusher iteration failed")


def start_flusher(db: Database, settings: Settings) -> asyncio.Task:
    return asyncio.create_task(flusher_loop(db, settings))


async def stop_flusher(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
