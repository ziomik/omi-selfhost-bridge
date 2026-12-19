"""WebSocket custom-STT server for Omi, backed by Deepgram.

Protocol (from the Omi custom-STT docs, https://docs.omi.me/doc/developer/custom-stt):
  * client -> server: binary frames of raw PCM16 mono 16 kHz, then the text
    frame ``{"type": "CloseStream"}`` when the stream ends;
  * server -> client: JSON objects ``{"segments": [{"text", "speaker", "start", "end"}]}``;
  * the connection is closed after 90 s without activity.

Design: a pendant session can last hours, so we never wait for CloseStream to
transcribe. Audio is cut into chunks of ``STT_SEGMENT_SECONDS``; each chunk is
transcribed in its own task, answered over the WebSocket as soon as it is ready,
and (optionally) forwarded to the bridge API's ``/omi/transcript`` webhook.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from ..config import Settings, get_settings
from .audio import duration_seconds, rms, seconds_to_bytes
from .deepgram import transcribe_pcm
from .segmenting import assign_groups

log = logging.getLogger(__name__)

MAX_PARALLEL_TRANSCRIPTIONS = 3


class _Conn:
    """Per-connection state used to group chunks into conversations."""

    def __init__(self, conn_id: str, connected_at: float) -> None:
        self.conn_id = conn_id
        self.connected_at = connected_at
        self.last_end: float | None = None
        self.group_no = 0
        self.previous: asyncio.Task | None = None


class SttServer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.segment_bytes = seconds_to_bytes(settings.stt_segment_seconds)
        self._http = httpx.AsyncClient(timeout=120.0)
        self._sem = asyncio.Semaphore(MAX_PARALLEL_TRANSCRIPTIONS)

    async def aclose(self) -> None:
        await self._http.aclose()

    # ── auth ─────────────────────────────────────────────────────────────────

    def _authorized(self, ws: ServerConnection) -> bool:
        expected = self.settings.stt_token
        if not expected:
            # Fail closed even if startup validation was bypassed.
            return self.settings.allow_insecure_no_stt_token
        query = parse_qs(urlsplit(ws.request.path).query)
        presented = (query.get("token") or [""])[0]
        return hmac.compare_digest(presented.encode(), expected.encode())

    # ── one connection ───────────────────────────────────────────────────────

    async def handle(self, ws: ServerConnection) -> None:
        peer = f"{ws.remote_address}"
        if not self._authorized(ws):
            log.warning("[%s] rejected: bad or missing token", peer)
            await ws.close(1008, "unauthorized")
            return

        conn_id = uuid.uuid4().hex[:8]
        conn = _Conn(conn_id, time.time())
        log.info("[%s] connected (conn=%s)", peer, conn_id)

        buffer = bytearray()
        offset = 0.0  # session-relative start of the buffered audio, in seconds
        tasks: list[asyncio.Task] = []
        send_lock = asyncio.Lock()
        chunk_no = 0
        reply = not self.settings.stt_early_ack

        def spawn(pcm: bytes, chunk_offset: float) -> None:
            nonlocal chunk_no
            chunk_no += 1
            task = asyncio.create_task(
                self._process_chunk(
                    ws, send_lock, pcm, chunk_offset, conn, chunk_no, previous=conn.previous,
                    reply=reply,
                )
            )
            conn.previous = task
            tasks.append(task)

        try:
            async for message in ws:
                if isinstance(message, bytes):
                    if not buffer and offset == 0.0 and chunk_no == 0:
                        log.info("[%s] audio started (first frame RMS=%.0f)", peer, rms(message))
                    buffer.extend(message)
                    if len(buffer) >= self.segment_bytes:
                        spawn(bytes(buffer), offset)
                        offset += duration_seconds(len(buffer))
                        buffer.clear()
                    continue
                if _is_close_stream(message):
                    log.info("[%s] CloseStream received", peer)
                    break
        except ConnectionClosed:
            log.info("[%s] connection closed without CloseStream", peer)

        if buffer:
            spawn(bytes(buffer), offset)

        if self.settings.stt_early_ack:
            # EXPERIMENTAL: answer immediately and deliver only via the webhook.
            with contextlib.suppress(ConnectionClosed):
                async with send_lock:
                    await ws.send(json.dumps({"segments": []}))
                await ws.close(1000)

        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for res in results:
                if isinstance(res, Exception):
                    log.error("[%s] chunk task failed: %r", peer, res)
        with contextlib.suppress(ConnectionClosed):
            await ws.close(1000)
        log.info("[%s] session complete (%d chunk(s))", peer, chunk_no)

    # ── one audio chunk ──────────────────────────────────────────────────────

    async def _process_chunk(
        self,
        ws: ServerConnection,
        send_lock: asyncio.Lock,
        pcm: bytes,
        offset: float,
        conn: _Conn,
        chunk_no: int,
        *,
        previous: asyncio.Task | None,
        reply: bool,
    ) -> None:
        tag = f"{conn.conn_id}#{chunk_no}"
        log.info("[%s] transcribing %.1fs of audio", tag, duration_seconds(len(pcm)))
        async with self._sem:
            try:
                segments = await transcribe_pcm(
                    self.settings, pcm, offset=offset, client=self._http
                )
            except Exception as exc:
                log.error("[%s] transcription failed: %s", tag, exc)
                return
        # Transcription runs in parallel, but grouping and forwarding must follow
        # chunk order so conversation boundaries are computed correctly.
        if previous is not None:
            await asyncio.gather(previous, return_exceptions=True)
        if not segments:
            log.info("[%s] no speech detected", tag)
            return

        if reply:
            with contextlib.suppress(ConnectionClosed):
                async with send_lock:
                    await ws.send(json.dumps({"segments": segments}))
        await self._forward(segments, conn, chunk_no)

    # ── forwarding to the bridge API ─────────────────────────────────────────

    async def _forward(
        self, segments: list[dict[str, Any]], conn: _Conn, chunk_no: int
    ) -> None:
        url = self.settings.forward_webhook_url
        if not url:
            return
        headers = {}
        if self.settings.forward_webhook_token:
            headers["Authorization"] = f"Bearer {self.settings.forward_webhook_token}"
        groups, conn.last_end, conn.group_no = assign_groups(
            segments, self.settings.stt_conversation_gap_seconds, conn.last_end, conn.group_no
        )
        for group_no, group in groups:
            started = datetime.fromtimestamp(conn.connected_at + group[0]["start"], tz=timezone.utc)
            params = {
                "uid": self.settings.forward_uid,
                "session_id": f"stt-{conn.conn_id}-{group_no}",
                "started_at": started.isoformat(),
            }
            try:
                resp = await self._http.post(url, params=params, json=group, headers=headers)
                log.info("[%s#%d] forwarded %d segment(s): HTTP %d",
                         conn.conn_id, chunk_no, len(group), resp.status_code)
            except httpx.HTTPError as exc:
                log.warning("[%s#%d] forward failed: %s",
                            conn.conn_id, chunk_no, type(exc).__name__)


def _is_close_stream(message: str) -> bool:
    try:
        data = json.loads(message)
    except json.JSONDecodeError:
        return False
    return isinstance(data, dict) and data.get("type") == "CloseStream"


def check_stt_startup_config(settings: Settings) -> None:
    """Fail closed: refuse to run an unauthenticated STT server by accident.

    An open STT server lets anyone who can reach the port spend your Deepgram
    credit and push transcripts into the bridge.
    """
    if settings.stt_token:
        return
    if not settings.allow_insecure_no_stt_token:
        raise RuntimeError(
            "STT_TOKEN is not set. Set it in .env (see .env.example) or, for local "
            "experiments only, set ALLOW_INSECURE_NO_STT_TOKEN=true."
        )
    log.warning(
        "ALLOW_INSECURE_NO_STT_TOKEN=true: the STT WebSocket accepts ANY client. "
        "Anyone who can reach this port can use your Deepgram credit and inject "
        "transcripts. Never use this on a reachable network."
    )


async def run(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    check_stt_startup_config(settings)
    if not settings.deepgram_api_key:
        log.warning("DEEPGRAM_API_KEY is not set: every transcription will fail")
    server = SttServer(settings)
    try:
        async with serve(
            server.handle,
            settings.stt_host,
            settings.stt_port,
            ping_interval=30,
            ping_timeout=None,
            close_timeout=10,
            max_size=2**20,
        ):
            log.info("STT server listening on ws://%s:%d", settings.stt_host, settings.stt_port)
            await asyncio.Future()
    finally:
        await server.aclose()
