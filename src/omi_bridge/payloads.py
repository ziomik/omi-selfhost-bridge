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


def normalize_action_items(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return items
    for item in raw:
        if isinstance(item, dict):
            items.append(
                {
                    "description": str(item.get("description", "")),
                    "completed": bool(item.get("completed", False)),
                }
            )
        elif isinstance(item, str) and item.strip():
            items.append({"description": item.strip(), "completed": False})
    return items


def conversation_from_payload(body: dict[str, Any], uid: str | None) -> dict[str, Any]:
    """Build a storable conversation from Omi's conversation-created payload."""
    structured = body.get("structured") or {}
    if not isinstance(structured, dict):
        structured = {}
    segments = body.get("transcript_segments") or []
    if not isinstance(segments, list):
        segments = []
    segments = [s for s in segments if isinstance(s, dict)]
    started = body.get("started_at") or body.get("created_at")
    finished = body.get("finished_at")
    return {
        "id": str(body.get("id") or f"omi-{int(time.time() * 1000)}"),
        "uid": uid,
        "title": structured.get("title") or "",
        "overview": structured.get("overview") or "",
        "emoji": structured.get("emoji") or "",
        "category": structured.get("category") or "other",
        "started_at": started,
        "finished_at": finished,
        "duration_seconds": duration_seconds(started, finished),
        "transcript_text": segments_to_text(segments),
        "transcript_segments": segments,
        "action_items": normalize_action_items(
            structured.get("action_items") or structured.get("actionItems")
        ),
        "events": structured.get("events") or [],
        "source": "omi-webhook",
        "raw_payload": body,
    }


def daily_summary_from_payload(body: dict[str, Any], uid: str | None) -> dict[str, Any]:
    """Build a storable daily summary from Omi's day-summary payload.

    The documented shape is ``{"uid", "created_at", "summary_json": {...}}``;
    a flat summary object is accepted as a fallback.
    """
    data = body.get("summary_json")
    if not isinstance(data, dict):
        data = body
    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    date = str(data.get("date") or "")
    return {
        "id": str(data.get("id") or f"daily-{uid or 'anon'}-{date or int(time.time())}"),
        "uid": uid or body.get("uid"),
        "date": date,
        "headline": str(data.get("headline") or "")[:300],
        "overview": str(data.get("overview") or ""),
        "day_emoji": str(data.get("day_emoji") or ""),
        "stats": stats,
        "raw_payload": body,
    }


def segments_from_payload(body: Any) -> list[dict[str, Any]]:
    """Extract real-time transcript segments.

    Documented shape is a bare JSON array of segments; an object wrapping the
    list under ``segments`` is accepted too.
    """
    if isinstance(body, dict):
        body = body.get("segments") or body.get("transcript_segments") or []
    if not isinstance(body, list):
        return []
    return [s for s in body if isinstance(s, dict) and str(s.get("text", "")).strip()]
