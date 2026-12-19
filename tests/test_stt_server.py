"""End-to-end test of the STT WebSocket server with a fake Deepgram backend."""

import asyncio
import json

import httpx
import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from omi_bridge.config import Settings
from omi_bridge.simulator import generate_pcm
from omi_bridge.stt.server import SttServer, check_stt_startup_config, run


def make_server(**overrides):
    forwarded = []
    if "stt_token" not in overrides:
        overrides.setdefault("allow_insecure_no_stt_token", True)

    def handler(request: httpx.Request) -> httpx.Response:
        if "deepgram.invalid" in str(request.url):
            assert request.url.params["encoding"] == "linear16"
            assert request.headers["authorization"] == "Token dg-key"
            return httpx.Response(200, json={"results": {"utterances": [
                {"transcript": "Hello from the pendant", "speaker": 0,
                 "start": 0.5, "end": 2.0, "confidence": 0.99}]}})
        forwarded.append({"params": dict(request.url.params),
                          "auth": request.headers.get("authorization"),
                          "body": json.loads(request.content)})
        return httpx.Response(200, json={"status": "ok"})

    settings = Settings(
        _env_file=None, deepgram_api_key="dg-key", deepgram_url="http://deepgram.invalid/v1/listen",
        stt_segment_seconds=1.0, forward_webhook_url="http://bridge.invalid/omi/transcript",
        forward_webhook_token="bridge-token", forward_uid="u1", **overrides,
    )
    server = SttServer(settings)
    server._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return server, forwarded


async def stream(url: str, seconds: float = 2.5) -> list[dict]:
    pcm = generate_pcm(seconds)
    received = []
    async with connect(url) as ws:
        for i in range(0, len(pcm), 3200):
            await ws.send(pcm[i : i + 3200])
        await ws.send(json.dumps({"type": "CloseStream"}))
        try:
            async for msg in ws:
                received.append(json.loads(msg))
        except ConnectionClosed:
            pass
    return received


async def test_chunking_reply_and_forward():
    server, forwarded = make_server()
    async with serve(server.handle, "127.0.0.1", 0) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        received = await asyncio.wait_for(stream(f"ws://127.0.0.1:{port}"), 10)
    await server.aclose()

    # 2.5 s of audio with 1 s chunks -> 3 chunks, each answered over the socket.
    segs = sorted((s for msg in received for s in msg["segments"]), key=lambda s: s["start"])
    assert [round(s["start"], 1) for s in segs] == [0.5, 1.5, 2.5]  # chunk offsets applied
    assert all(s["text"] == "Hello from the pendant" for s in segs)
    # and forwarded to the bridge with Bearer auth (token never in the URL)
    assert len(forwarded) == 3
    assert forwarded[0]["auth"] == "Bearer bridge-token"
    assert forwarded[0]["params"]["uid"] == "u1"
    # contiguous chunks belong to the same conversation -> same session id
    assert len({f["params"]["session_id"] for f in forwarded}) == 1
    assert "token" not in forwarded[0]["params"]


async def test_early_ack_mode_sends_empty_segments_but_still_forwards():
    server, forwarded = make_server(stt_early_ack=True)
    async with serve(server.handle, "127.0.0.1", 0) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        received = await asyncio.wait_for(stream(f"ws://127.0.0.1:{port}", 1.5), 10)
        await asyncio.sleep(0.2)
    await server.aclose()
    assert received == [{"segments": []}]
    assert len(forwarded) >= 1


async def test_token_required_when_configured():
    server, _ = make_server(stt_token="s3cret")
    async with serve(server.handle, "127.0.0.1", 0) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        with pytest.raises(ConnectionClosed):
            async with connect(f"ws://127.0.0.1:{port}/?token=wrong") as ws:
                await ws.recv()
        ok = await asyncio.wait_for(stream(f"ws://127.0.0.1:{port}/?token=s3cret", 0.5), 10)
    await server.aclose()
    assert isinstance(ok, list)


def test_startup_refuses_without_stt_token():
    with pytest.raises(RuntimeError, match="STT_TOKEN"):
        check_stt_startup_config(Settings(_env_file=None))


async def test_run_refuses_without_stt_token():
    with pytest.raises(RuntimeError, match="STT_TOKEN"):
        await run(Settings(_env_file=None))


def test_startup_accepts_token():
    check_stt_startup_config(Settings(_env_file=None, stt_token="x"))


def test_insecure_opt_out_starts_with_strong_warning(caplog):
    with caplog.at_level("WARNING"):
        check_stt_startup_config(Settings(_env_file=None, allow_insecure_no_stt_token=True))
    assert "ANY client" in caplog.text


async def test_no_token_rejects_connections_unless_opted_out():
    # Startup validation bypassed on purpose: the handler must still fail closed.
    server, _ = make_server(allow_insecure_no_stt_token=False)
    async with serve(server.handle, "127.0.0.1", 0) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        with pytest.raises(ConnectionClosed):
            async with connect(f"ws://127.0.0.1:{port}/") as ws:
                await ws.recv()
    await server.aclose()
