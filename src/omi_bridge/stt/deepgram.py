"""Deepgram pre-recorded transcription of one raw PCM chunk."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from ..config import Settings
from .audio import CHANNELS, SAMPLE_RATE
from .segmenting import utterances_to_segments

log = logging.getLogger(__name__)


async def transcribe_pcm(
    settings: Settings,
    pcm: bytes,
    *,
    offset: float = 0.0,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Transcribe raw PCM16 mono audio; returns session-relative Omi-style segments.

    Raw PCM is sent directly (``encoding=linear16``), so no WAV container or
    ffmpeg is needed. Raises on HTTP errors so callers can decide what to do.
    """
    if not settings.deepgram_api_key:
        raise RuntimeError("DEEPGRAM_API_KEY is not set")
    params = {
        "model": settings.deepgram_model,
        "encoding": "linear16",
        "sample_rate": str(SAMPLE_RATE),
        "channels": str(CHANNELS),
        "punctuate": "true",
        "smart_format": "true",
        "utterances": "true",
        "diarize": "true",
        "language": settings.stt_language,  # e.g. "en", "it", or "multi"
    }
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=120.0)
    try:
        resp = await client.post(
            settings.deepgram_url,
            params=params,
            headers={
                "Authorization": f"Token {settings.deepgram_api_key}",
                "Content-Type": "application/octet-stream",
            },
            content=pcm,
        )
        resp.raise_for_status()
        data = resp.json()
    finally:
        if own_client:
            await client.aclose()
    utterances = (data.get("results") or {}).get("utterances") or []
    return utterances_to_segments(utterances, offset=offset)
