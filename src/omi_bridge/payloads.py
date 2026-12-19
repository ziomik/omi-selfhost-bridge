"""Normalise the JSON that Omi sends into the shapes we store.

Field names follow the official Omi integration docs
(https://docs.omi.me/doc/developer/apps/Integrations). Omi has used both
``action_items`` and ``actionItems`` over time, so both are accepted.
Parsing is deliberately tolerant: unknown fields are ignored and missing ones
become sensible defaults, because a webhook that answers 4xx/5xx may be retried
or disabled by the sender.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

DEFAULT_MAX_SEGMENTS = 5_000
DEFAULT_MAX_FIELD_CHARS = 20_000
MAX_ID_CHARS = 200


class PayloadTooLarge(ValueError):
    """The payload has more items than the configured limit."""


def _text(value: Any, limit: int) -> str:
    """Text field: empty for missing values, ``str()`` otherwise, cut to ``limit``."""
    if value is None or value is False:
        return ""
    return str(value)[:limit]


def _check_count(items: Any, max_items: int, what: str) -> None:
    if isinstance(items, list) and len(items) > max_items:
        raise PayloadTooLarge(f"Too many {what} (limit {max_items})")


def parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def duration_seconds(started_at: Any, finished_at: Any) -> int | None:
    start, end = parse_iso(started_at), parse_iso(finished_at)
    if start is None or end is None:
        return None
    try:
        return max(0, int((end - start).total_seconds()))
    except TypeError:  # naive vs aware datetimes
        return None


def segments_to_text(segments: list[dict[str, Any]]) -> str:
    parts = []
    for seg in segments:
        text = seg.get("text") if isinstance(seg, dict) else None
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return " ".join(parts)


def normalize_action_items(
    raw: Any,
    *,
    max_items: int = DEFAULT_MAX_SEGMENTS,
    max_field: int = DEFAULT_MAX_FIELD_CHARS,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return items
    for item in raw[:max_items]:
        if isinstance(item, dict):
            items.append(
                {
                    "description": _text(item.get("description"), max_field),
                    "completed": bool(item.get("completed", False)),
                }
            )
        elif isinstance(item, str) and item.strip():
            items.append({"description": item.strip()[:max_field], "completed": False})
    return items


def conversation_from_payload(
    body: dict[str, Any],
    uid: str | None,
    *,
    max_segments: int = DEFAULT_MAX_SEGMENTS,
    max_field: int = DEFAULT_MAX_FIELD_CHARS,
) -> dict[str, Any]:
    """Build a storable conversation from Omi's conversation-created payload.

    Raises :class:`PayloadTooLarge` if the payload has more than ``max_segments``
    transcript segments, events or action items; text fields longer than
    ``max_field`` characters are truncated.
    """
    structured = body.get("structured") or {}
    if not isinstance(structured, dict):
        structured = {}
    segments = body.get("transcript_segments") or []
    if not isinstance(segments, list):
        segments = []
    _check_count(segments, max_segments, "transcript segments")
    segments = [_limit_segment(s, max_field) for s in segments if isinstance(s, dict)]
    actions = structured.get("action_items") or structured.get("actionItems")
    events = structured.get("events") or []
    _check_count(actions, max_segments, "action items")
    _check_count(events, max_segments, "events")
    started = _timestamp(body.get("started_at") or body.get("created_at"))
    finished = _timestamp(body.get("finished_at"))
    return {
        "id": _text(body.get("id") or f"omi-{int(time.time() * 1000)}", MAX_ID_CHARS),
        "uid": uid,
        "title": _text(structured.get("title"), max_field),
        "overview": _text(structured.get("overview"), max_field),
        "emoji": _text(structured.get("emoji"), 32),
        "category": _text(structured.get("category"), 100) or "other",
        "started_at": started,
        "finished_at": finished,
        "duration_seconds": duration_seconds(started, finished),
        "transcript_text": segments_to_text(segments),
        "transcript_segments": segments,
        "action_items": normalize_action_items(
            actions, max_items=max_segments, max_field=max_field
        ),
        "events": events if isinstance(events, list) else [],
        "source": "omi-webhook",
        "raw_payload": body,
    }


def _limit_segment(segment: dict[str, Any], max_field: int) -> dict[str, Any]:
    """Make ``text`` a string (never dropped for being the wrong type) and cap it."""
    text = segment.get("text")
    if text is None or (isinstance(text, str) and len(text) <= max_field):
        return segment
    return {**segment, "text": _text(text, max_field)}


def _timestamp(value: Any) -> str | None:
    """Timestamps are stored as given when they are strings; anything else becomes text."""
    if value is None or value == "":
        return None
    return _text(value, 100)


def daily_summary_from_payload(
    body: dict[str, Any], uid: str | None, *, max_field: int = DEFAULT_MAX_FIELD_CHARS
) -> dict[str, Any]:
    """Build a storable daily summary from Omi's day-summary payload.

    The documented shape is ``{"uid", "created_at", "summary_json": {...}}``;
    a flat summary object is accepted as a fallback.
    """
    data = body.get("summary_json")
    if not isinstance(data, dict):
        data = body
    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    date = _text(data.get("date"), 100)
    return {
        "id": _text(
            data.get("id") or f"daily-{uid or 'anon'}-{date or int(time.time())}", MAX_ID_CHARS
        ),
        "uid": uid or (_text(body.get("uid"), MAX_ID_CHARS) or None),
        "date": date,
        "headline": _text(data.get("headline"), 300),
        "overview": _text(data.get("overview"), max_field),
        "day_emoji": _text(data.get("day_emoji"), 32),
        "stats": stats,
        "raw_payload": body,
    }


def segments_from_payload(
    body: Any,
    *,
    max_segments: int = DEFAULT_MAX_SEGMENTS,
    max_field: int = DEFAULT_MAX_FIELD_CHARS,
) -> list[dict[str, Any]]:
    """Extract real-time transcript segments.

    Documented shape is a bare JSON array of segments; an object wrapping the
    list under ``segments`` is accepted too. Raises :class:`PayloadTooLarge`
    above ``max_segments``; segment text is truncated at ``max_field``.
    """
    if isinstance(body, dict):
        body = body.get("segments") or body.get("transcript_segments") or []
    if not isinstance(body, list):
        return []
    _check_count(body, max_segments, "segments")
    return [
        _limit_segment(s, max_field)
        for s in body
        if isinstance(s, dict) and str(s.get("text", "")).strip()
    ]
