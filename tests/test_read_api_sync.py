"""Additive read-API features used by omi-alterego (incremental sync, API contract)."""

import asyncio
import json
from types import SimpleNamespace

from omi_bridge import API_VERSION, __version__

from .conftest import AUTH


async def post(client, conv_id, title="T", text="hello world", **extra):
    body = {"id": conv_id, "started_at": "2026-01-01T10:00:00+00:00",
            "structured": {"title": title},
            "transcript_segments": [{"text": text, "start": 0}], **extra}
    r = await client.post("/omi/conversation", headers=AUTH, json=body)
    assert r.status_code == 200


# ── contract ─────────────────────────────────────────────────────────────────


async def test_healthz_exposes_only_status_version_and_api_version(client):
    body = (await client.get("/healthz")).json()
    assert body == {"status": "ok", "version": __version__, "api_version": API_VERSION}
    assert isinstance(API_VERSION, int)


# ── backwards compatibility: defaults are unchanged ──────────────────────────


async def test_default_list_shape_is_unchanged(client):
    await post(client, "c1")
    row = (await client.get("/api/conversations", headers=AUTH)).json()[0]
    assert set(row) == {"id", "uid", "title", "overview", "emoji", "category", "started_at",
                        "finished_at", "duration_seconds", "source"}


async def test_get_one_conversation_shape_is_unchanged(client):
    await post(client, "c1")
    conv = (await client.get("/api/conversations/c1", headers=AUTH)).json()
    assert {"transcript_text", "transcript_segments", "received_at"} <= set(conv)
    assert "raw_payload" not in conv


async def test_default_order_is_still_newest_first(client):
    for i, day in enumerate(["01", "03", "02"]):
        await client.post("/omi/conversation", headers=AUTH, json={
            "id": f"o{i}", "started_at": f"2026-01-{day}T10:00:00+00:00"})
    ids = [c["id"] for c in (await client.get("/api/conversations", headers=AUTH)).json()]
    assert ids == ["o1", "o2", "o0"]


# ── include ──────────────────────────────────────────────────────────────────


async def test_include_transcript_and_received_at(client):
    await post(client, "c1", text="the quick brown fox")
    row = (await client.get("/api/conversations", headers=AUTH,
                            params={"include": "transcript,received_at"})).json()[0]
    assert row["transcript_text"] == "the quick brown fox"
    assert isinstance(row["received_at"], float)
    only_t = (await client.get("/api/conversations", headers=AUTH,
                               params={"include": "transcript"})).json()[0]
    assert "transcript_text" in only_t and "received_at" not in only_t


async def test_unknown_include_is_422(client):
    r = await client.get("/api/conversations", headers=AUTH, params={"include": "raw_payload"})
    assert r.status_code == 422
    assert "raw_payload" in r.text  # echoes the rejected value only, nothing else


# ── incremental sync ─────────────────────────────────────────────────────────


async def test_updated_asc_orders_by_write_time_and_includes_received_at(client):
    await client.post("/omi/conversation", headers=AUTH, json={
        "id": "late-start", "started_at": "2026-02-01T00:00:00+00:00"})
    await asyncio.sleep(0.01)
    await client.post("/omi/conversation", headers=AUTH, json={
        "id": "early-start", "started_at": "2026-01-01T00:00:00+00:00"})
    rows = (await client.get("/api/conversations", headers=AUTH,
                             params={"order": "updated_asc"})).json()
    assert [r["id"] for r in rows] == ["late-start", "early-start"]  # write order
    assert rows[0]["received_at"] < rows[1]["received_at"]


async def test_updated_since_cursor_walks_forward_without_repeats(client):
    cursor = None
    seen = []
    for i in range(3):
        await post(client, f"s{i}")
        await asyncio.sleep(0.01)
    while True:
        params = {"order": "updated_asc", "limit": 2}
        if cursor is not None:
            params["updated_since"] = cursor
        rows = (await client.get("/api/conversations", headers=AUTH, params=params)).json()
        if not rows:
            break
        seen += [r["id"] for r in rows]
        cursor = rows[-1]["received_at"]
    assert seen == ["s0", "s1", "s2"]


async def test_resending_a_conversation_updates_received_at(client):
    await post(client, "same", title="first")
    first = (await client.get("/api/conversations/same", headers=AUTH)).json()["received_at"]
    await asyncio.sleep(0.01)
    await post(client, "same", title="second")
    second = (await client.get("/api/conversations/same", headers=AUTH)).json()["received_at"]
    assert second > first
    changed = (await client.get("/api/conversations", headers=AUTH, params={
        "order": "updated_asc", "updated_since": first})).json()
    assert [(c["id"], c["title"]) for c in changed] == [("same", "second")]


async def test_updated_since_is_exclusive(client):
    await post(client, "x")
    ts = (await client.get("/api/conversations/x", headers=AUTH)).json()["received_at"]
    rows = (await client.get("/api/conversations", headers=AUTH,
                             params={"updated_since": ts})).json()
    assert rows == []


async def test_updated_since_accepts_iso_and_epoch(client):
    await post(client, "y")
    for value in ("2000-01-01T00:00:00Z", "2000-01-01T00:00:00", "946684800", "946684800.5"):
        rows = (await client.get("/api/conversations", headers=AUTH,
                                 params={"updated_since": value})).json()
        assert [r["id"] for r in rows] == ["y"], value
    future = (await client.get("/api/conversations", headers=AUTH,
                               params={"updated_since": "2999-01-01T00:00:00Z"})).json()
    assert future == []


async def test_bad_updated_since_and_order_are_422(client):
    for params in ({"updated_since": "yesterday"}, {"order": "random"}):
        r = await client.get("/api/conversations", headers=AUTH, params=params)
        assert r.status_code == 422


async def test_sync_combines_with_uid_filter_and_limit_cap(client):
    await client.post("/omi/conversation", params={"uid": "a"}, headers=AUTH, json={"id": "a1"})
    await client.post("/omi/conversation", params={"uid": "b"}, headers=AUTH, json={"id": "b1"})
    rows = (await client.get("/api/conversations", headers=AUTH,
                             params={"uid": "a", "order": "updated_asc"})).json()
    assert [r["id"] for r in rows] == ["a1"]
    assert (await client.get("/api/conversations", headers=AUTH,
                             params={"limit": 501})).status_code == 422


# ── auth and limits are unchanged ────────────────────────────────────────────


async def test_new_parameters_do_not_bypass_auth(client):
    r = await client.get("/api/conversations",
                         params={"order": "updated_asc", "include": "transcript"})
    assert r.status_code == 401


async def test_transcript_only_appears_when_asked_even_for_large_text(client):
    await post(client, "big", text="word " * 2000)
    default = (await client.get("/api/conversations", headers=AUTH)).json()
    assert "transcript_text" not in json.dumps(default)


# ── cursor correctness (review finding: ties and concurrent writers) ─────────


async def sync_all(client, limit):
    cursor, seen = None, []
    for _ in range(50):
        params = {"order": "updated_asc", "limit": limit}
        if cursor is not None:
            params["updated_since"] = repr(cursor)
        rows = (await client.get("/api/conversations", headers=AUTH, params=params)).json()
        if not rows:
            return seen
        seen += [r["id"] for r in rows]
        cursor = rows[-1]["received_at"]
    raise AssertionError("cursor did not terminate")


async def test_identical_clock_readings_still_get_distinct_increasing_received_at(
    client, monkeypatch
):
    monkeypatch.setattr("omi_bridge.db.time", SimpleNamespace(time=lambda: 1000.0))  # frozen
    for i in range(3):
        await client.post("/omi/conversation", headers=AUTH, json={"id": f"t{i}"})
    rows = (await client.get("/api/conversations", headers=AUTH,
                             params={"order": "updated_asc"})).json()
    stamps = [r["received_at"] for r in rows]
    assert [r["id"] for r in rows] == ["t0", "t1", "t2"]
    assert stamps == sorted(set(stamps)) and len(stamps) == 3
    assert await sync_all(client, limit=2) == ["t0", "t1", "t2"]  # c2 is not lost


async def test_clock_going_backwards_cannot_put_a_write_behind_the_cursor(client, monkeypatch):
    times = iter([2000.0, 1500.0, 1400.0])
    monkeypatch.setattr("omi_bridge.db.time", SimpleNamespace(time=lambda: next(times)))
    for i in range(3):
        await client.post("/omi/conversation", headers=AUTH, json={"id": f"b{i}"})
    assert await sync_all(client, limit=1) == ["b0", "b1", "b2"]


async def test_concurrent_writers_yield_unique_ordered_stamps(client):
    await asyncio.gather(*[
        client.post("/omi/conversation", headers=AUTH, json={"id": f"w{i}"}) for i in range(25)
    ])
    rows = (await client.get("/api/conversations", headers=AUTH,
                             params={"order": "updated_asc", "limit": 100})).json()
    stamps = [r["received_at"] for r in rows]
    assert len(rows) == 25 and len(set(stamps)) == 25 and stamps == sorted(stamps)
    assert sorted(await sync_all(client, limit=7)) == sorted(f"w{i}" for i in range(25))


async def test_realtime_flush_also_gets_a_fresh_ordered_stamp(client, app, settings):
    from omi_bridge.sessions import flush_stale_sessions

    await post(client, "before")
    await client.post("/omi/transcript", headers=AUTH, params={"session_id": "rt"},
                      json=[{"text": "a realtime sentence here", "start": 0}])
    await flush_stale_sessions(app.state.db, settings)
    await post(client, "after")
    ids = await sync_all(client, limit=1)
    assert ids[0] == "before" and ids[-1] == "after" and len(ids) == 3


async def test_legacy_timestamp_ties_are_repaired_on_startup(tmp_path):
    import aiosqlite

    from omi_bridge.db import Database

    path = str(tmp_path / "legacy.db")
    database = Database(path)
    await database.init()
    async with aiosqlite.connect(path) as conn:
        for cid in ("l0", "l1", "l2"):
            await conn.execute(
                "INSERT INTO conversations (id, received_at) VALUES (?, 1000.0)", (cid,)
            )
        await conn.commit()
    await Database(path).init()
    rows = await database.list_conversations(order="updated_asc", limit=10)
    stamps = [r["received_at"] for r in rows]
    assert [r["id"] for r in rows] == ["l0", "l1", "l2"]
    assert stamps == sorted(set(stamps)) and stamps[0] == 1000.0


# ── input validation (review findings) ───────────────────────────────────────


async def test_non_finite_or_negative_updated_since_is_422(client):
    for value in ("nan", "NaN", "inf", "-inf", "1e999", "-5", "-0.5"):
        r = await client.get("/api/conversations", headers=AUTH, params={"updated_since": value})
        assert r.status_code == 422, value


async def test_limit_is_capped_when_transcripts_are_included(client):
    ok = await client.get("/api/conversations", headers=AUTH,
                          params={"include": "transcript", "limit": 100})
    assert ok.status_code == 200
    too_many = await client.get("/api/conversations", headers=AUTH,
                                params={"include": "transcript", "limit": 101})
    assert too_many.status_code == 422
    # without transcripts the old maximum still applies
    assert (await client.get("/api/conversations", headers=AUTH,
                             params={"limit": 500})).status_code == 200


async def test_received_at_is_indexed_so_sync_and_writes_stay_cheap(app):
    async with app.state.db.connect() as conn:
        cur = await conn.execute(
            "EXPLAIN QUERY PLAN SELECT MAX(received_at) FROM conversations"
        )
        plan = " ".join(str(tuple(r)) for r in await cur.fetchall())
        cur = await conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM conversations WHERE received_at > 1 "
            "ORDER BY received_at, id LIMIT 10"
        )
        plan += " ".join(str(tuple(r)) for r in await cur.fetchall())
    assert "idx_conversations_received" in plan


# ── include=segments (used by omi-alterego's twin) ───────────────────────────


async def post_segments(client, conv_id, segments):
    r = await client.post("/omi/conversation", headers=AUTH, json={
        "id": conv_id, "started_at": "2026-01-01T10:00:00+00:00", "transcript_segments": segments})
    assert r.status_code == 200


async def test_include_segments_returns_the_documented_shape(client):
    await post_segments(client, "s1", [
        {"text": "hello there", "speaker": "SPEAKER_00", "speakerId": 0, "is_user": True,
         "start": 0.0, "end": 2.5, "translations": ["x"], "secret_field": "do not leak"},
        {"text": "hi", "speaker": "SPEAKER_01", "speakerId": 1, "is_user": False,
         "start": 3, "end": 4}])
    (row,) = (await client.get("/api/conversations", headers=AUTH,
                               params={"include": "segments"})).json()
    assert [set(s) for s in row["transcript_segments"]] == [
        {"text", "speaker", "speakerId", "is_user", "start", "end"}] * 2
    first, second = row["transcript_segments"]
    assert first == {"text": "hello there", "speaker": "SPEAKER_00", "speakerId": 0,
                     "is_user": True, "start": 0.0, "end": 2.5}
    assert second["is_user"] is False and second["start"] == 3.0
    assert "secret_field" not in json.dumps(row)
    assert "transcript_text" not in row  # only what was asked for


async def test_segments_are_absent_unless_requested_and_default_shape_is_unchanged(client):
    await post_segments(client, "s1", [{"text": "x y z", "speaker": "A"}])
    row = (await client.get("/api/conversations", headers=AUTH)).json()[0]
    assert "transcript_segments" not in row
    assert set(row) == {"id", "uid", "title", "overview", "emoji", "category", "started_at",
                        "finished_at", "duration_seconds", "source"}


async def test_odd_stored_segments_are_coerced_to_plain_types(client):
    await post_segments(client, "odd", [
        {"text": ["a", "b"], "speaker": 7, "speakerId": "x", "is_user": "yes",
         "start": "1", "end": None},
        "not a dict", None, {"text": None}])
    (row,) = (await client.get("/api/conversations", headers=AUTH,
                               params={"include": "segments"})).json()
    segs = row["transcript_segments"]
    assert len(segs) == 2
    assert segs[0] == {"text": "['a', 'b']", "speaker": "7", "speakerId": None,
                       "is_user": None, "start": None, "end": None}
    assert segs[1]["text"] == "" and segs[1]["speaker"] is None


async def test_segments_limit_is_capped_and_auth_still_applies(client):
    ok = await client.get("/api/conversations", headers=AUTH,
                          params={"include": "segments", "limit": 50})
    assert ok.status_code == 200
    too_many = await client.get("/api/conversations", headers=AUTH,
                                params={"include": "segments", "limit": 51})
    assert too_many.status_code == 422
    assert (await client.get("/api/conversations",
                             params={"include": "segments"})).status_code == 401


async def test_segments_combine_with_incremental_sync(client):
    await post_segments(client, "a", [{"text": "one two", "is_user": True}])
    await post_segments(client, "b", [{"text": "three four", "is_user": False}])
    rows = (await client.get("/api/conversations", headers=AUTH, params={
        "order": "updated_asc", "include": "transcript,segments,received_at"})).json()
    assert [r["id"] for r in rows] == ["a", "b"]
    assert rows[0]["transcript_segments"][0]["is_user"] is True
    assert rows[1]["transcript_text"] == "three four" and "received_at" in rows[1]


async def test_segments_per_conversation_are_capped_and_the_cut_is_marked(client, monkeypatch):
    monkeypatch.setattr("omi_bridge.db.MAX_SEGMENTS_SERVED", 3)
    await post_segments(client, "long", [{"text": f"line {i}"} for i in range(5)])
    await post_segments(client, "short", [{"text": "only"}])
    rows = {r["id"]: r for r in (await client.get(
        "/api/conversations", headers=AUTH, params={"include": "segments"})).json()}
    texts = [s["text"] for s in rows["long"]["transcript_segments"]]
    assert texts == ["line 0", "line 1", "line 2"]
    assert rows["long"]["transcript_segments_truncated"] is True
    assert "transcript_segments_truncated" not in rows["short"]


async def test_single_conversation_endpoint_is_unchanged(client):
    await post_segments(client, "raw", [{"text": "hi", "custom": "kept"}])
    conv = (await client.get("/api/conversations/raw", headers=AUTH)).json()
    assert conv["transcript_segments"][0]["custom"] == "kept"
