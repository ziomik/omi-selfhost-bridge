from omi_bridge.enrich import extract_json
from omi_bridge.stt.audio import BYTES_PER_SECOND, rms, seconds_to_bytes
from omi_bridge.stt.segmenting import assign_groups, utterances_to_segments


def test_utterances_filtered_and_offset():
    utts = [
        {"transcript": "Hello there", "speaker": 1, "start": 1.0, "end": 2.0, "confidence": 0.9},
        {"transcript": "ok", "speaker": 0, "start": 2.0, "end": 2.2, "confidence": 0.9},   # short
        {"transcript": "mumble", "speaker": 0, "start": 3.0, "end": 4.0, "confidence": 0.1},  # low
    ]
    assert utterances_to_segments(utts, offset=120.0) == [
        {"text": "Hello there", "speaker": "SPEAKER_01", "start": 121.0, "end": 122.0}
    ]


def test_audio_helpers():
    assert seconds_to_bytes(2) == 2 * BYTES_PER_SECOND
    assert rms(b"\x00\x00" * 100) == 0.0
    assert rms(b"") == 0.0


def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Sure!\n```json\n{"a": 2}\n```') == {"a": 2}
    assert extract_json("no json here") == {}
    assert extract_json("{broken") == {}


def test_assign_groups_carries_state_across_chunks():
    chunk1 = [{"text": "a", "start": 0, "end": 10}, {"text": "b", "start": 100, "end": 110}]
    groups, last_end, group_no = assign_groups(chunk1, 90, None, 0)
    assert [(g, [s["text"] for s in segs]) for g, segs in groups] == [(0, ["a"]), (1, ["b"])]

    # next chunk continues right after "b": same conversation as "b"
    chunk2 = [{"text": "c", "start": 115, "end": 120}]
    groups, last_end, group_no = assign_groups(chunk2, 90, last_end, group_no)
    assert [(g, [s["text"] for s in segs]) for g, segs in groups] == [(1, ["c"])]

    # a long pause after "c" opens a new conversation
    later = [{"text": "d", "start": 300, "end": 305}]
    groups, _, group_no = assign_groups(later, 90, last_end, group_no)
    assert groups[0][0] == 2
