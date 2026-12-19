"""Additive read-API features used by omi-alterego (incremental sync, API contract)."""

import asyncio
import json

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
