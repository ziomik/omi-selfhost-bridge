"""SQLite storage layer (async, via aiosqlite)."""

from __future__ import annotations

import json
import math
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id                  TEXT PRIMARY KEY,
    uid                 TEXT,
    title               TEXT,
    overview            TEXT,
    emoji               TEXT,
    category            TEXT,
    started_at          TEXT,
    finished_at         TEXT,
    duration_seconds    INTEGER,
    transcript_text     TEXT,
    transcript_segments TEXT,   -- JSON array
    action_items        TEXT,   -- JSON array
    events              TEXT,   -- JSON array
    source              TEXT,   -- "omi-webhook" | "realtime-session"
    raw_payload         TEXT,   -- original JSON, kept for re-processing
    received_at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_started ON conversations(started_at);
CREATE INDEX IF NOT EXISTS idx_conversations_uid ON conversations(uid);
-- cursor for incremental sync and the MAX(received_at) used on every write
CREATE INDEX IF NOT EXISTS idx_conversations_received ON conversations(received_at);

CREATE TABLE IF NOT EXISTS daily_summaries (
    id          TEXT PRIMARY KEY,
    uid         TEXT,
    date        TEXT,
    headline    TEXT,
    overview    TEXT,
    day_emoji   TEXT,
    stats       TEXT,           -- JSON object
    raw_payload TEXT,
    received_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_daily_date ON daily_summaries(date);

-- Real-time transcript segments waiting for their session to go silent.
-- Persisted so a restart never loses an in-flight session.
CREATE TABLE IF NOT EXISTS realtime_segments (
    row_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    uid         TEXT,
    segment     TEXT NOT NULL,  -- JSON object
    received_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rt_session ON realtime_segments(session_id);
"""

_JSON_COLUMNS = ("transcript_segments", "action_items", "events", "stats")


def _decode(row: aiosqlite.Row | None, *, drop_raw: bool = True) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for col in _JSON_COLUMNS:
        if col in data and isinstance(data[col], str):
            data[col] = json.loads(data[col])
    if drop_raw:
        data.pop("raw_payload", None)
    return data


async def _make_received_at_unique(db: aiosqlite.Connection) -> None:
    """One-time repair for rows written before 0.2.0, which could share a timestamp.

    Incremental sync relies on ``received_at`` being strictly increasing per write
    (see ``upsert_conversation``). Ties are nudged apart, keeping their order.
    """
    cur = await db.execute(
        "SELECT 1 FROM conversations GROUP BY received_at HAVING COUNT(*) > 1 LIMIT 1"
    )
    if await cur.fetchone() is None:
        return
    cur = await db.execute("SELECT id, received_at FROM conversations ORDER BY received_at, rowid")
    previous = None
    for row in await cur.fetchall():
        value = row["received_at"]
        if previous is not None and value <= previous:
            value = previous + 0.00001
            await db.execute(
                "UPDATE conversations SET received_at=? WHERE id=?", (value, row["id"])
            )
        previous = value




MAX_SEGMENTS_SERVED = 2_000


def public_segments(
    raw: Any, limit: int = MAX_SEGMENTS_SERVED
) -> tuple[list[dict[str, Any]], bool]:
    """The documented, bounded shape of stored transcript segments for the read API.

    Only these fields leave the bridge: ``text``, ``speaker``, ``speakerId``, ``is_user``,
    ``start`` and ``end`` (anything else a sender put in a segment stays in the database).
    Values are coerced to plain types so clients can rely on the shape. At most ``limit``
    segments are returned; the second value says whether the rest was left out.
    """
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return [], False
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, dict):
            continue
        seg: dict[str, Any] = {"text": str(item.get("text") or "")}
        seg["speaker"] = str(item["speaker"])[:100] if item.get("speaker") is not None else None
        sid = item.get("speakerId")
        seg["speakerId"] = sid if isinstance(sid, int) and not isinstance(sid, bool) else None
        flag = item.get("is_user")
        seg["is_user"] = flag if isinstance(flag, bool) else None
        for key in ("start", "end"):
            num = item.get(key)
            ok = isinstance(num, (int, float)) and not isinstance(num, bool)
            seg[key] = float(num) if ok and math.isfinite(num) else None
        out.append(seg)
        if len(out) >= limit:
            return out, any(isinstance(x, dict) for x in items[idx + 1 :])
    return out, False


class Database:
    def __init__(self, path: str) -> None:
        self.path = path

    async def init(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        async with self.connect() as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.executescript(SCHEMA)
            await _make_received_at_unique(db)
            await db.commit()

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[aiosqlite.Connection]:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            yield db

    # ── conversations ────────────────────────────────────────────────────────

    async def upsert_conversation(
        self, conv: dict[str, Any], *, db: aiosqlite.Connection | None = None
    ) -> None:
        # ``received_at`` is the sync cursor for other tools, so it must grow with
        # every write in commit order. It is therefore computed *inside* the write
        # statement (SQLite serialises writers): never earlier than "now", and
        # always strictly greater than any value already stored, so there are no
        # ties and a slow writer cannot land behind a cursor that already moved on.
        sql = """
            INSERT INTO conversations (id, uid, title, overview, emoji, category,
                started_at, finished_at, duration_seconds, transcript_text,
                transcript_segments, action_items, events, source, raw_payload,
                received_at)
            VALUES (:id, :uid, :title, :overview, :emoji, :category, :started_at,
                :finished_at, :duration_seconds, :transcript_text, :transcript_segments,
                :action_items, :events, :source, :raw_payload,
                MAX(:received_at,
                    COALESCE((SELECT MAX(received_at) FROM conversations), 0) + 0.00001))
            ON CONFLICT(id) DO UPDATE SET
                uid=excluded.uid, title=excluded.title, overview=excluded.overview,
                emoji=excluded.emoji, category=excluded.category,
                started_at=excluded.started_at, finished_at=excluded.finished_at,
                duration_seconds=excluded.duration_seconds,
                transcript_text=excluded.transcript_text,
                transcript_segments=excluded.transcript_segments,
                action_items=excluded.action_items, events=excluded.events,
                source=excluded.source, raw_payload=excluded.raw_payload,
                received_at=excluded.received_at
        """
        params = {
            **conv,
            "transcript_segments": json.dumps(conv.get("transcript_segments") or []),
            "action_items": json.dumps(conv.get("action_items") or []),
            "events": json.dumps(conv.get("events") or []),
            "raw_payload": json.dumps(conv.get("raw_payload") or {}),
            "received_at": time.time(),
        }
        if db is not None:
            await db.execute(sql, params)
            return
        async with self.connect() as conn:
            await conn.execute(sql, params)
            await conn.commit()

    async def get_conversation(self, conv_id: str) -> dict[str, Any] | None:
        async with self.connect() as db:
            cur = await db.execute("SELECT * FROM conversations WHERE id=?", (conv_id,))
            return _decode(await cur.fetchone())

    async def list_conversations(
        self,
        *,
        uid: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
        updated_since: float | None = None,
        order: str = "newest",
        with_transcript: bool = False,
        with_received_at: bool = False,
        with_segments: bool = False,
    ) -> list[dict[str, Any]]:
        """List conversations.

        ``order="newest"`` (default) sorts by start time, newest first.
        ``order="updated_asc"`` sorts by last write (``received_at``) ascending, which is
        what a client needs to sync incrementally; it always includes ``received_at``.
        ``updated_since`` keeps only rows written strictly after that epoch time.
        """
        where, args = [], []
        if uid:
            where.append("uid=?")
            args.append(uid)
        if updated_since is not None:
            where.append("received_at > ?")
            args.append(updated_since)
        if q:
            where.append("(title LIKE ? OR overview LIKE ? OR transcript_text LIKE ?)")
            like = f"%{q}%"
            args += [like, like, like]
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        updated_asc = order == "updated_asc"
        columns = (
            "id, uid, title, overview, emoji, category, started_at, finished_at, "
            "duration_seconds, source"
        )
        if with_transcript:
            columns += ", transcript_text"
        if with_segments:
            columns += ", transcript_segments"
        if with_received_at or updated_asc:
            columns += ", received_at"
        order_by = (
            "received_at ASC, id ASC"
            if updated_asc
            else "COALESCE(started_at, '') DESC, received_at DESC"
        )
        async with self.connect() as db:
            cur = await db.execute(
                f"SELECT {columns} FROM conversations {clause} "
                f"ORDER BY {order_by} LIMIT ? OFFSET ?",
                (*args, limit, offset),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        if with_segments:
            for row in rows:
                segs, truncated = public_segments(
                    row["transcript_segments"], MAX_SEGMENTS_SERVED
                )
                row["transcript_segments"] = segs
                if truncated:
                    row["transcript_segments_truncated"] = True
        return rows

    # ── daily summaries ──────────────────────────────────────────────────────

    async def upsert_daily_summary(self, s: dict[str, Any]) -> None:
        async with self.connect() as db:
            await db.execute(
                """INSERT INTO daily_summaries
                     (id, uid, date, headline, overview, day_emoji, stats, raw_payload,
                      received_at)
                   VALUES (:id, :uid, :date, :headline, :overview, :day_emoji, :stats,
                      :raw_payload, :received_at)
                   ON CONFLICT(id) DO UPDATE SET
                     uid=excluded.uid, date=excluded.date, headline=excluded.headline,
                     overview=excluded.overview, day_emoji=excluded.day_emoji,
                     stats=excluded.stats, raw_payload=excluded.raw_payload,
                     received_at=excluded.received_at""",
                {
                    **s,
                    "stats": json.dumps(s.get("stats") or {}),
                    "raw_payload": json.dumps(s.get("raw_payload") or {}),
                    "received_at": time.time(),
                },
            )
            await db.commit()

    async def list_daily_summaries(
        self, *, uid: str | None = None, limit: int = 31
    ) -> list[dict[str, Any]]:
        clause, args = ("WHERE uid=?", [uid]) if uid else ("", [])
        async with self.connect() as db:
            cur = await db.execute(
                f"SELECT * FROM daily_summaries {clause} ORDER BY date DESC LIMIT ?",
                (*args, limit),
            )
            return [_decode(r) for r in await cur.fetchall()]  # type: ignore[misc]

    # ── real-time sessions ───────────────────────────────────────────────────

    async def add_realtime_segments(
        self, session_id: str, uid: str | None, segments: list[dict[str, Any]]
    ) -> None:
        now = time.time()
        async with self.connect() as db:
            await db.executemany(
                "INSERT INTO realtime_segments (session_id, uid, segment, received_at) "
                "VALUES (?,?,?,?)",
                [(session_id, uid, json.dumps(s), now) for s in segments],
            )
            await db.commit()

    async def session_load(self, session_id: str) -> tuple[int, int]:
        """Return (open sessions, buffered segments in ``session_id``)."""
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT COUNT(DISTINCT session_id), "
                "COALESCE(SUM(session_id = ?), 0) FROM realtime_segments",
                (session_id,),
            )
            row = await cur.fetchone()
        return int(row[0]), int(row[1])

    async def stale_session_ids(self, older_than_seconds: float) -> list[str]:
        cutoff = time.time() - older_than_seconds
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT session_id FROM realtime_segments "
                "GROUP BY session_id HAVING MAX(received_at) < ?",
                (cutoff,),
            )
            return [r[0] for r in await cur.fetchall()]

    async def read_session(
        self, session_id: str
    ) -> tuple[list[dict[str, Any]], str | None, int, float]:
        """Return (segments, uid, last_row_id, first_received_at) for a session."""
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT row_id, uid, segment, received_at FROM realtime_segments "
                "WHERE session_id=? ORDER BY row_id",
                (session_id,),
            )
            rows = await cur.fetchall()
        if not rows:
            return [], None, 0, 0.0
        segments = [json.loads(r["segment"]) for r in rows]
        return segments, rows[0]["uid"], rows[-1]["row_id"], rows[0]["received_at"]

    async def commit_session_flush_discard(self, session_id: str, last_row_id: int) -> None:
        async with self.connect() as db:
            await db.execute(
                "DELETE FROM realtime_segments WHERE session_id=? AND row_id<=?",
                (session_id, last_row_id),
            )
            await db.commit()

    async def commit_session_flush(
        self, session_id: str, last_row_id: int, conv: dict[str, Any]
    ) -> None:
        """Atomically store the conversation and drop the buffered segments."""
        async with self.connect() as db:
            await self.upsert_conversation(conv, db=db)
            await db.execute(
                "DELETE FROM realtime_segments WHERE session_id=? AND row_id<=?",
                (session_id, last_row_id),
            )
            await db.commit()
