"""Constants and helpers for the raw audio Omi streams to a custom STT server.

Per the Omi custom-STT docs the app sends raw PCM: signed 16-bit little-endian,
mono, no WAV header, 16 kHz on current hardware (Opus is decoded by the app
before sending).
"""

from __future__ import annotations

import math
import struct

SAMPLE_RATE = 16_000
SAMPLE_WIDTH = 2  # bytes (16-bit)
CHANNELS = 1
BYTES_PER_SECOND = SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS  # 32_000


def seconds_to_bytes(seconds: float) -> int:
    # Keep sample alignment (2 bytes per sample).
    return int(seconds * BYTES_PER_SECOND) // SAMPLE_WIDTH * SAMPLE_WIDTH


def duration_seconds(num_bytes: int) -> float:
    return num_bytes / BYTES_PER_SECOND


def rms(pcm: bytes) -> float:
    """Root-mean-square amplitude of a PCM16 buffer (0 = digital silence)."""
    n = len(pcm) // SAMPLE_WIDTH
    if n == 0:
        return 0.0
    samples = struct.unpack_from(f"<{n}h", pcm)
    return math.sqrt(sum(s * s for s in samples) / n)
