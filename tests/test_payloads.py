"""Unexpected JSON types must be stored as text, never lost or crash the background task."""

from omi_bridge.payloads import (
    conversation_from_payload,
    daily_summary_from_payload,
    segments_from_payload,
)

from .conftest import AUTH


def test_non_string_structured_fields_are_coerced_not_dropped():
    conv = conversation_from_payload(
        {
            "id": 123,
            "started_at": 1767225600,
            "finished_at": ["x"],
            "structured": {
                "title": ["Project", "timeline"],
                "overview": {"a": 1},
                "emoji": 7,
                "category": ["work"],
                "action_items": [{"description": ["do", "it"], "completed": 1}],
            },
            "transcript_segments": [{"text": ["hello", "world"]}, {"text": 42}],
        },
        "u1",
    )
    assert conv["id"] == "123"
    assert conv["title"] == "['Project', 'timeline']"
    assert conv["overview"] == "{'a': 1}"
    assert conv["emoji"] == "7"
    assert conv["category"] == "['work']"
    assert conv["started_at"] == "1767225600"
    assert conv["finished_at"] == "['x']"
    assert conv["duration_seconds"] is None
    assert conv["action_items"] == [{"description": "['do', 'it']", "completed": True}]
    assert "hello" in conv["transcript_text"] and "42" in conv["transcript_text"]


def test_missing_and_empty_values_stay_empty():
    conv = conversation_from_payload({"structured": {"title": None, "emoji": ""}}, None)
    assert conv["title"] == "" and conv["emoji"] == "" and conv["category"] == "other"
    assert conv["started_at"] is None


def test_daily_summary_coerces_types():
    s = daily_summary_from_payload(
        {"uid": 5, "summary_json": {"date": 20260101, "headline": ["Big", "day"], "overview": 3}},
        None,
    )
    assert s["uid"] == "5"
    assert s["date"] == "20260101"
    assert s["headline"] == "['Big', 'day']"
    assert s["overview"] == "3"


def test_realtime_segment_text_is_coerced():
    segs = segments_from_payload([{"text": ["a", "b"]}, {"text": ""}, {"text": 5}])
    assert [s["text"] for s in segs] == ["['a', 'b']", "5"]


async def test_odd_types_survive_the_full_webhook_roundtrip(client):
    body = {
        "id": "odd",
        "started_at": 1767225600,
        "structured": {"title": ["a", "b"], "events": "not-a-list"},
        "transcript_segments": [{"text": ["hi", "there"]}],
    }
    r = await client.post("/omi/conversation", headers=AUTH, json=body)
    assert r.status_code == 200
    conv = (await client.get("/api/conversations/odd", headers=AUTH)).json()
    assert conv["title"] == "['a', 'b']"
    assert "hi" in conv["transcript_text"]
    assert conv["events"] == []
