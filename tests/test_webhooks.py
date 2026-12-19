import httpx

from omi_bridge.sessions import flush_stale_sessions
from omi_bridge.simulator import (
    sample_conversation,
    sample_daily_summary,
    sample_realtime_segments,
)

from .conftest import AUTH


async def test_conversation_roundtrip(client):
    body = sample_conversation()
    r = await client.post("/omi/conversation", params={"uid": "u1"}, headers=AUTH, json=body)
    assert r.json() == {"status": "ok", "id": body["id"]}

    conv = (await client.get(f"/api/conversations/{body['id']}", headers=AUTH)).json()
    assert conv["title"] == "Project timeline"
    assert conv["uid"] == "u1"
    assert conv["duration_seconds"] == 240
    assert "first draft" in conv["transcript_text"]
    assert conv["action_items"] == [
        {"description": "Review the draft on Friday", "completed": False}
    ]
    assert "raw_payload" not in conv  # raw payload is stored but not exposed


async def test_camel_case_action_items_and_resend_is_idempotent(client):
    body = {"id": "c1", "structured": {"title": "T", "actionItems": [{"description": "x"}, "y"]}}
    for _ in range(2):
        await client.post("/omi/conversation", headers=AUTH, json=body)
    listing = (await client.get("/api/conversations", headers=AUTH)).json()
    assert [c["id"] for c in listing] == ["c1"]
    conv = (await client.get("/api/conversations/c1", headers=AUTH)).json()
    assert [a["description"] for a in conv["action_items"]] == ["x", "y"]


async def test_invalid_json_is_400(client):
    r = await client.post("/omi/conversation", headers=AUTH, content=b"not json")
    assert r.status_code == 400


async def test_list_search_and_pagination(client):
    for i, title in enumerate(["Alpha plan", "Beta plan", "Gamma"]):
        await client.post("/omi/conversation", headers=AUTH, json={
            "id": f"s{i}", "started_at": f"2026-01-0{i + 1}T10:00:00+00:00",
            "structured": {"title": title}})
    found = (await client.get("/api/conversations", headers=AUTH, params={"q": "plan"})).json()
    assert {c["id"] for c in found} == {"s0", "s1"}
    page = (await client.get("/api/conversations", headers=AUTH, params={"limit": 1})).json()
    assert [c["id"] for c in page] == ["s2"]  # newest first


async def test_daily_summary_roundtrip(client):
    body = sample_daily_summary("u1")
    r = await client.post("/omi/daily-summary", params={"uid": "u1"}, headers=AUTH, json=body)
    assert r.status_code == 200
    rows = (await client.get("/api/daily-summaries", headers=AUTH)).json()
    assert rows[0]["headline"].startswith("A focused day")
    assert rows[0]["stats"]["total_conversations"] == 3


async def test_realtime_session_is_flushed_into_a_conversation(client, app, settings):
    r = await client.post("/omi/transcript", params={"session_id": "S1", "uid": "u1"},
                          headers=AUTH, json=sample_realtime_segments())
    assert r.json()["accepted"] == 2

    flushed = await flush_stale_sessions(app.state.db, settings)
    assert len(flushed) == 1
    conv = (await client.get(f"/api/conversations/{flushed[0]}", headers=AUTH)).json()
    assert conv["source"] == "realtime-session"
    assert "dentist" in conv["transcript_text"]
    # buffer is emptied, so a second flush does nothing
    assert await flush_stale_sessions(app.state.db, settings) == []


async def test_active_session_is_not_flushed(client, app, settings):
    settings.session_silence_timeout = 3600
    await client.post("/omi/transcript", params={"session_id": "S2"},
                      headers=AUTH, json=sample_realtime_segments())
    assert await flush_stale_sessions(app.state.db, settings) == []


async def test_tiny_session_is_dropped(client, app, settings):
    await client.post("/omi/transcript", params={"session_id": "S3"}, headers=AUTH,
                      json=[{"text": "uh"}])
    assert await flush_stale_sessions(app.state.db, settings) == []
    assert (await client.get("/api/conversations", headers=AUTH)).json() == []


async def test_empty_transcript_payload_is_accepted(client):
    r = await client.post("/omi/transcript", headers=AUTH, json=[])
    assert r.json()["accepted"] == 0


async def test_enrichment_fills_title_when_enabled(client, app, settings, monkeypatch):
    settings.enrichment_base_url = "http://llm.invalid/v1"
    settings.enrichment_model = "m"

    def handler(request: httpx.Request) -> httpx.Response:
        reply = '```json\n{"title": "Errands", "overview": "Dentist and parcel.", ' \
                '"action_items": ["Book dentist"]}\n```'
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    real_client = httpx.AsyncClient

    monkeypatch.setattr(
        "omi_bridge.enrich.httpx.AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    await client.post("/omi/transcript", params={"session_id": "S4"}, headers=AUTH,
                      json=sample_realtime_segments())
    [conv_id] = await flush_stale_sessions(app.state.db, settings)
    conv = (await client.get(f"/api/conversations/{conv_id}", headers=AUTH)).json()
    assert conv["title"] == "Errands"
    assert conv["action_items"][0]["description"] == "Book dentist"


async def test_enrichment_failure_still_stores_transcript(client, app, settings, monkeypatch):
    settings.enrichment_base_url = "http://llm.invalid/v1"
    settings.enrichment_model = "m"
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "omi_bridge.enrich.httpx.AsyncClient",
        lambda **kw: real_client(
            transport=httpx.MockTransport(lambda r: httpx.Response(500)), **kw),
    )
    await client.post("/omi/transcript", params={"session_id": "S5"}, headers=AUTH,
                      json=sample_realtime_segments())
    [conv_id] = await flush_stale_sessions(app.state.db, settings)
    conv = (await client.get(f"/api/conversations/{conv_id}", headers=AUTH)).json()
    assert conv["title"] == "" and "dentist" in conv["transcript_text"]


# ── request limits ───────────────────────────────────────────────────────────


async def test_oversized_body_is_413_by_content_length(client):
    big = b'{"id":"x","pad":"' + b"a" * 6_000_000 + b'"}'
    r = await client.post("/omi/conversation", headers=AUTH, content=big)
    assert r.status_code == 413
    assert (await client.get("/api/conversations", headers=AUTH)).json() == []


async def test_oversized_chunked_body_is_413(client):
    async def chunks():
        for _ in range(6):
            yield b"a" * 1_000_000  # no Content-Length: counted while streaming

    r = await client.post("/omi/conversation", headers=AUTH, content=chunks())
    assert r.status_code == 413


async def test_body_just_under_the_limit_is_accepted(client):
    pad = "a" * 1_000_000
    r = await client.post("/omi/conversation", headers=AUTH, json={"id": "ok", "pad": pad})
    assert r.status_code == 200


async def test_too_many_segments_is_413(client, settings):
    segs = [{"text": "hi there", "start": i} for i in range(settings.max_segments + 1)]
    r = await client.post("/omi/transcript", headers=AUTH, json=segs)
    assert r.status_code == 413
    r = await client.post(
        "/omi/conversation", headers=AUTH, json={"id": "big", "transcript_segments": segs}
    )
    assert r.status_code == 413


async def test_long_fields_are_truncated(client, settings):
    long = "x" * (settings.max_field_chars + 500)
    body = {"id": "long", "structured": {"title": long, "overview": long},
            "transcript_segments": [{"text": long}]}
    assert (await client.post("/omi/conversation", headers=AUTH, json=body)).status_code == 200
    conv = (await client.get("/api/conversations/long", headers=AUTH)).json()
    assert len(conv["title"]) == settings.max_field_chars
    assert len(conv["overview"]) == settings.max_field_chars
    assert len(conv["transcript_segments"][0]["text"]) == settings.max_field_chars


async def test_realtime_session_count_is_capped(client, settings):
    segs = [{"text": "hello world", "start": 0}]
    for i in range(settings.max_realtime_sessions):
        r = await client.post("/omi/transcript", headers=AUTH, json=segs,
                              params={"session_id": f"s{i}"})
        assert r.status_code == 200
    r = await client.post("/omi/transcript", headers=AUTH, json=segs,
                          params={"session_id": "one-too-many"})
    assert r.status_code == 429
    # an already-open session keeps working
    r = await client.post("/omi/transcript", headers=AUTH, json=segs,
                          params={"session_id": "s0"})
    assert r.status_code == 200


async def test_realtime_session_buffer_is_capped(client, settings):
    segs = [{"text": "hello world", "start": 0}] * 1000
    for _ in range(settings.max_session_segments // 1000):
        r = await client.post("/omi/transcript", headers=AUTH, json=segs,
                              params={"session_id": "busy"})
        assert r.status_code == 200
    r = await client.post("/omi/transcript", headers=AUTH, json=segs,
                          params={"session_id": "busy"})
    assert r.status_code == 429


async def test_overlong_session_id_is_422(client):
    r = await client.post("/omi/transcript", headers=AUTH, json=[{"text": "hello world"}],
                          params={"session_id": "s" * 500})
    assert r.status_code == 422
