"""Pure helpers that shape transcription results (no I/O, easy to test)."""

from __future__ import annotations

from typing import Any

MIN_UTTERANCE_CHARS = 3
MIN_CONFIDENCE = 0.3


def utterances_to_segments(
    utterances: list[dict[str, Any]], *, offset: float = 0.0
) -> list[dict[str, Any]]:
    """Convert Deepgram utterances to Omi-style segments.

    ``offset`` is the start of this audio chunk within the whole session, so
    the returned ``start``/``end`` are session-relative.
    """
    segments = []
    for utt in utterances:
        text = str(utt.get("transcript", "")).strip()
        if len(text) < MIN_UTTERANCE_CHARS or utt.get("confidence", 1.0) < MIN_CONFIDENCE:
            continue
        speaker = utt.get("speaker")
        try:
            label = f"SPEAKER_{int(speaker):02d}"
        except (TypeError, ValueError):
            label = "SPEAKER_00"
        segments.append(
            {
                "text": text,
                "speaker": label,
                "start": round(float(utt.get("start", 0.0)) + offset, 2),
                "end": round(float(utt.get("end", 0.0)) + offset, 2),
            }
        )
    return segments


def assign_groups(
    segments: list[dict[str, Any]],
    gap_seconds: float,
    last_end: float | None,
    group_no: int,
) -> tuple[list[tuple[int, list[dict[str, Any]]]], float | None, int]:
    """Assign segments to conversation groups across consecutive audio chunks.

    A pause of ``gap_seconds`` or more since the previous segment (even if it
    fell in an earlier chunk) opens a new group. Returns the groups as
    ``(group_no, segments)`` plus the updated ``(last_end, group_no)`` state.
    """
    groups: list[tuple[int, list[dict[str, Any]]]] = []
    for seg in segments:
        if last_end is not None and seg["start"] - last_end >= gap_seconds:
            group_no += 1
        if not groups or groups[-1][0] != group_no:
            groups.append((group_no, []))
        groups[-1][1].append(seg)
        last_end = seg["end"]
    return groups, last_end, group_no
