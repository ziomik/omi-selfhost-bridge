"""Omi simulator: try the whole stack without a pendant.

Sub-commands
  webhooks     send sample conversation / daily-summary / real-time payloads
  stt          stream a PCM16 16 kHz mono file (or generated audio) like the Omi app
  fake-stt-backend
               a tiny stand-in for Deepgram that returns canned utterances, so
               the STT server can be exercised with no API key

The payloads mirror the shapes in the official Omi docs. This is a test
tool: passing it proves the bridge handles those shapes, not that a real device
or the Omi app behaves identically.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import struct
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request

from .stt.audio import BYTES_PER_SECOND, SAMPLE_RATE

# ── sample payloads ──────────────────────────────────────────────────────────


def sample_conversation(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(minutes=4)
    return {
        "id": str(uuid.uuid4()),
        "created_at": now.isoformat(),
        "started_at": start.isoformat(),
        "finished_at": now.isoformat(),
        "transcript_segments": [
            {"text": "Let's discuss the project timeline.", "speaker": "SPEAKER_00",
             "speakerId": 0, "is_user": True, "start": 0.0, "end": 3.5},
            {"text": "I can have the first draft ready by Friday.", "speaker": "SPEAKER_01",
             "speakerId": 1, "is_user": False, "start": 4.0, "end": 8.0},
        ],
        "structured": {
            "title": "Project timeline",
            "overview": "A short chat about when the first draft will be ready.",
            "emoji": "📅",
            "category": "work",
            "action_items": [{"description": "Review the draft on Friday", "completed": False}],
            "events": [],
        },
        "discarded": False,
    }


def sample_daily_summary(uid: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "uid": uid,
        "created_at": now.isoformat(),
        "summary_json": {
            "id": str(uuid.uuid4()),
            "date": now.date().isoformat(),
            "headline": "A focused day with three short work conversations",
            "day_emoji": "💼",
            "stats": {"total_conversations": 3, "total_duration_minutes": 42,
                      "action_items_count": 2},
        },
    }


def sample_realtime_segments() -> list[dict[str, Any]]:
    return [
        {"text": "Remember to book the dentist for next week.", "speaker": "SPEAKER_00",
         "speakerId": 0, "is_user": True, "start": 0.0, "end": 3.0},
        {"text": "And pick up the parcel on the way home.", "speaker": "SPEAKER_00",
         "speakerId": 0, "is_user": True, "start": 3.5, "end": 6.0},
    ]


def generate_pcm(seconds: float, freq: float = 440.0) -> bytes:
    """A quiet sine tone as PCM16 mono 16 kHz (stand-in audio for protocol tests)."""
    n = int(seconds * SAMPLE_RATE)
    return struct.pack(
        f"<{n}h", *(int(3000 * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n))
    )


# ── commands ─────────────────────────────────────────────────────────────────


async def cmd_webhooks(args: argparse.Namespace) -> int:
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    base = args.base_url.rstrip("/")
    ok = True
    async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
        calls = [
            ("conversation", f"{base}/omi/conversation", sample_conversation()),
            ("daily-summary", f"{base}/omi/daily-summary", sample_daily_summary(args.uid)),
            ("transcript", f"{base}/omi/transcript", sample_realtime_segments()),
        ]
        for name, url, body in calls:
            resp = await client.post(url, params={"uid": args.uid, "session_id": "sim-session"},
                                     json=body)
            print(f"POST {name:<14} -> {resp.status_code} {resp.text.strip()}")
            ok &= resp.status_code == 200
    return 0 if ok else 1


async def cmd_stt(args: argparse.Namespace) -> int:
    from websockets.asyncio.client import connect

    if args.file:
        pcm = Path(args.file).read_bytes()
    else:
        pcm = generate_pcm(args.seconds)
    frame = BYTES_PER_SECOND // 10  # 100 ms frames, like a live stream
    url = args.url + (f"?token={args.token}" if args.token else "")
    async with connect(url) as ws:
        for i in range(0, len(pcm), frame):
            await ws.send(pcm[i : i + frame])
        await ws.send(json.dumps({"type": "CloseStream"}))
        print(f"sent {len(pcm)} bytes, waiting for segments...")
        try:
            async for message in ws:
                print("<-", message)
        except Exception as exc:  # connection closed by the server
            print("closed:", type(exc).__name__)
    return 0


def build_fake_backend():
    app = FastAPI(title="fake deepgram")

    @app.post("/v1/listen")
    async def listen(request: Request) -> dict[str, Any]:
        audio = await request.body()
        seconds = len(audio) / BYTES_PER_SECOND
        return {
            "metadata": {"duration": seconds},
            "results": {
                "utterances": [
                    {"transcript": "This is a simulated transcript.", "speaker": 0,
                     "start": 0.5, "end": 3.0, "confidence": 0.99},
                    {"transcript": "Here is a reply from another speaker.", "speaker": 1,
                     "start": 3.5, "end": 6.0, "confidence": 0.97},
                ]
            },
        }

    return app


def cmd_fake_backend(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(build_fake_backend(), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="omi-bridge-sim", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("webhooks", help="send sample webhook payloads")
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--token", default="")
    p.add_argument("--uid", default="sim-user")

    p = sub.add_parser("stt", help="stream audio to the STT server")
    p.add_argument("--url", default="ws://127.0.0.1:8767")
    p.add_argument("--token", default="")
    p.add_argument("--file", help="raw PCM16 16kHz mono file (default: generated tone)")
    p.add_argument("--seconds", type=float, default=5.0)

    p = sub.add_parser("fake-stt-backend", help="run a fake Deepgram endpoint")
    p.add_argument("--port", type=int, default=9999)

    args = parser.parse_args(argv)
    if args.cmd == "webhooks":
        return asyncio.run(cmd_webhooks(args))
    if args.cmd == "stt":
        return asyncio.run(cmd_stt(args))
    return cmd_fake_backend(args)


if __name__ == "__main__":
    sys.exit(main())
