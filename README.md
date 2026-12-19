# omi-selfhost-bridge

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)
<!-- TODO(maintainer): add the CI badge once the repository URL is known:
[![CI](https://github.com/<owner>/<repo>/actions/workflows/ci.yml/badge.svg)](https://github.com/<owner>/<repo>/actions) -->

**Keep your [Omi](https://www.omi.me) conversations on your own server.**

`omi-selfhost-bridge` is a small, self-hosted companion for the Omi wearable. It does two things:

1. **Webhook receiver** – accepts Omi's *conversation*, *daily summary* and *real-time transcript* webhooks, stores them in a local SQLite database, and exposes a tiny authenticated JSON API (list, search, fetch).
2. **Custom STT server** – a WebSocket speech-to-text endpoint for Omi's *Custom transcription* mode. It receives the raw audio stream, transcribes it with [Deepgram](https://deepgram.com) (language and model are configurable), answers Omi with transcript segments and can forward them to the receiver, so what you say ends up in *your* database.

## What it gives the Omi community

* **Your own copy of your data.** Every conversation, summary and transcript lands in a SQLite file you own: searchable with `sqlite3`, `curl` or your own scripts, easy to back up, easy to feed into other tools.
* **Bring-your-own transcription.** Omi supports a *Custom* transcription provider. This project is a working, documented server for it: pick your language and Deepgram model, keep the transcripts yourself.
* **A readable starting point for integrations.** Webhook payloads, the custom-STT protocol, session handling and a simulator, all in about 1,700 lines of commented Python in `src/`, plus tests. Fork it and build your own.
* **Small footprint.** SQLite plus two Python processes; `pip install` or Docker. Tested on Linux x86-64.

### A quick taste

```bash
pip install -e . && cp .env.example .env            # edit .env: API_TOKEN and STT_TOKEN (+ DEEPGRAM_API_KEY, FORWARD_WEBHOOK_TOKEN for STT)
omi-bridge-api &  omi-bridge-stt &                  # webhook API on :8000, custom STT on :8767
export API_TOKEN=<same value as in .env>
curl -H "Authorization: Bearer $API_TOKEN" "http://127.0.0.1:8000/api/conversations?q=timeline"
```

Then point the Omi app's webhook and *Custom* transcription fields at your server ([details below](#connecting-the-real-omi-app)). No pendant at hand? The [simulator](#quickstart-about-5-minutes-no-pendant-no-api-key) lets you try everything first.

> **Status: early (v0.3).** The Python code (webhooks, STT server, sessions, simulator) is covered by automated tests and an end-to-end run against the bundled **Omi simulator**. The Dockerfile and `docker-compose.yml` were built and run with fake tokens and the simulator (Docker Compose v5.1.4); the nginx example has **not** been tested (the GitHub CI workflow runs on every push and is green). The architecture comes from the author's personal setup, which was used daily with a real Omi pendant (firmware 3.0.19, Custom STT and webhooks) until the device failed (battery). This repository is a clean rewrite for public use: the rewrite is tested with the simulator and automated tests and has **not** been repeated on real hardware, because the author's pendant is out of service. See [Known limitations](#known-limitations). Issues and field reports from real devices are very welcome.

## Architecture

```mermaid
flowchart LR
    subgraph Omi["Omi pendant + phone app"]
        P[Pendant] -- BLE --> A[Omi app]
    end
    A -- "raw PCM16 audio (WebSocket)" --> S["STT server<br/>omi-bridge-stt"]
    S -- "audio chunks (HTTPS)" --> D[(Deepgram)]
    D -- "utterances" --> S
    S -- "{segments:[...]}" --> A
    S -- "transcript segments (webhook)" --> W
    A -- "conversation / daily summary /<br/>real-time transcript webhooks" --> W["Webhook API<br/>omi-bridge-api"]
    W --> DB[(SQLite)]
    W -. "optional" .-> L["Your LLM<br/>(OpenAI-compatible)"]
    U[You / your scripts] -- "GET /api/..." --> W
```

| Component | Command | Default port | What it does |
|---|---|---|---|
| Webhook API | `omi-bridge-api` | 8000 | `POST /omi/conversation`, `/omi/daily-summary`, `/omi/transcript`; read API under `/api/…`; `GET /healthz` |
| STT server | `omi-bridge-stt` | 8767 | WebSocket endpoint for Omi *Custom* transcription |
| Simulator | `omi-bridge-sim` | – | Sends Omi-shaped payloads/audio so you can test without a pendant |

Webhook formats and the STT protocol follow the official docs: [Integrations](https://docs.omi.me/doc/developer/apps/Integrations) and [Custom STT](https://docs.omi.me/doc/developer/custom-stt).

## Quickstart (about 5 minutes, no pendant, no API key)

Requires Python 3.10+.

```bash
git clone <this-repo-url> omi-selfhost-bridge && cd omi-selfhost-bridge
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# put a random secret in API_TOKEN and another one in STT_TOKEN (both are required):
python -c "import secrets; print(secrets.token_hex(32))"   # run twice, paste into .env

pytest -q                       # 67 tests, a few seconds
```

Run the stack and exercise it with the simulator. Open three terminals (virtualenv active in each, in the project directory so `.env` is picked up):

```bash
# 1. Deepgram stand-in (port 9999) so no API key is needed
omi-bridge-sim fake-stt-backend

# 2. Webhook API (short timeouts so you don't wait two minutes for the demo)
SESSION_SILENCE_TIMEOUT=5 SESSION_FLUSH_INTERVAL=2 omi-bridge-api

# 3. STT server, pointed at the fake backend; STT_TOKEN comes from .env,
#    FORWARD_WEBHOOK_TOKEN must equal API_TOKEN
DEEPGRAM_API_KEY=fake DEEPGRAM_URL=http://127.0.0.1:9999/v1/listen \
  STT_SEGMENT_SECONDS=2 FORWARD_WEBHOOK_TOKEN=<your API_TOKEN> omi-bridge-stt
```

Then, in a fourth terminal:

```bash
TOKEN=<your API_TOKEN>
STT_TOKEN=<your STT_TOKEN>
omi-bridge-sim webhooks --token $TOKEN     # POSTs a sample conversation, daily summary, real-time segments
omi-bridge-sim stt --seconds 3 --token $STT_TOKEN             # streams audio, prints the segments the server answers with
sleep 8                                    # let the real-time sessions go quiet and flush

curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/conversations
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/api/conversations?q=simulated"
```

You should see the sample conversation plus conversations built from the real-time segments and the audio stream. (By default a real-time session is stored after 120 seconds of quiet; the demo shortens that.)

### What you should see

Output of the simulator against a local instance (simulated data only, no real audio or people):

```text
$ omi-bridge-sim webhooks --token $TOKEN
POST conversation   -> 200 {"status":"ok","id":"9333c900-34d8-4b26-a428-6ede910c6839"}
POST daily-summary  -> 200 {"status":"ok","id":"f8f90ad1-20ec-4ad9-b279-df7b2661f7b2"}
POST transcript     -> 200 {"status":"ok","accepted":2,"session_id":"sim-session"}

$ omi-bridge-sim stt --seconds 3 --token $STT_TOKEN
sent 96000 bytes, waiting for segments...
<- {"segments": [{"text": "This is a simulated transcript.", "speaker": "SPEAKER_00", "start": 0.5, "end": 3.0}, {"text": "Here is a reply from another speaker.", "speaker": "SPEAKER_01", "start": 3.5, "end": 6.0}]}
<- {"segments": [{"text": "This is a simulated transcript.", "speaker": "SPEAKER_00", "start": 2.5, "end": 5.0}, {"text": "Here is a reply from another speaker.", "speaker": "SPEAKER_01", "start": 5.5, "end": 8.0}]}
```

(The transcript text comes from the bundled fake Deepgram backend; with a real key you get your audio's words.) A few seconds later, the stored conversations:

```text
$ curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/conversations
2026-12-19T19:09:43  realtime-session  (untitled)      <- built from the audio stream
2026-12-19T19:09:41  realtime-session  (untitled)      <- built from real-time webhook segments
2026-12-19T19:05:41  omi-webhook       Project timeline
```

(The listing above is the API's JSON reduced to one line per conversation. Real-time sessions have no title unless you enable the optional [enrichment](#optional-titles-and-summaries-for-your-own-transcripts).)

### With Docker

```bash
cp .env.example .env     # set API_TOKEN, STT_TOKEN, DEEPGRAM_API_KEY, STT_LANGUAGE, FORWARD_WEBHOOK_TOKEN
docker compose up -d --build
curl http://127.0.0.1:8000/healthz
```

The compose file sets the container-side paths and hosts for you. If you run the image with plain `docker run --env-file .env`, also pass `-e DATABASE_PATH=/data/omi_bridge.db -v omi-data:/data -e API_HOST=0.0.0.0`.

## Part of a small family

This project only receives and stores. [omi-alterego](https://github.com/ziomik/omi-alterego) is an optional layer that reads this API to add tags, summaries, memory and more, and [omi-selfhost-stack](https://github.com/ziomik/omi-selfhost-stack) runs both with one `docker compose`. Compatibility: bridge 0.2.x and 0.3.x (`api_version` 1) work with omi-alterego 0.1.x; omi-alterego's optional "twin" needs 0.3.0 for `include=segments`.

## Connecting the real Omi app

Omi needs HTTPS/WSS endpoints reachable from your phone. Put a TLS reverse proxy in front (example: [`docs/nginx.example.conf`](docs/nginx.example.conf)), then in the Omi app enable **Settings → Developer Mode → Developer Settings** and fill in:

| Omi setting | Value |
|---|---|
| Memory (conversation) Creation Webhook | `https://bridge.example.com/omi/conversation?token=<API_TOKEN>` |
| Day Summary Webhook | `https://bridge.example.com/omi/daily-summary?token=<API_TOKEN>` |
| Real-Time Transcript Webhook *(optional)* | `https://bridge.example.com/omi/transcript?token=<API_TOKEN>` |
| Transcription → **Custom** | `wss://stt.example.com/?token=<STT_TOKEN>` |

Notes:

* The Omi docs describe the webhook entries and the custom-STT protocol, but **do not specify** the URL scheme or authentication for custom STT. `wss://` plus a `?token=` query parameter is what this project uses and expects; it is our convention, not an Omi requirement.
* If the URL you enter already has `?token=…`, the sender may append its own `?uid=…` with a second `?`. The API recognises this form (`token=SECRET?uid=abc`) and recovers both values. We observed this behaviour in practice; it is not documented by Omi.
* You do not have to use both halves. The webhook API works on its own with Omi's cloud transcription; the STT server is only needed if you pick *Custom* transcription.
* Per the Omi docs, custom transcription applies to audio transcribed *as you record*. Recordings stored on the device and synced later are transcribed by Omi, not by your server.

## Configuration

Everything is configured through environment variables or a `.env` file; [`.env.example`](.env.example) lists every option with comments. The important ones:

| Variable | Default | Purpose |
|---|---|---|
| `API_TOKEN` | *(required)* | Shared secret for webhooks and the read API. The API refuses to start without it. |
| `DATABASE_PATH` | `./data/omi_bridge.db` | SQLite file |
| `ALLOWED_UIDS` | *(any)* | Restrict to specific Omi user IDs |
| `DEEPGRAM_API_KEY` | – | Needed by the STT server |
| `DEEPGRAM_MODEL` / `STT_LANGUAGE` | `nova-3` / `en` | Model and language (`it`, `de`, …, or `multi`) |
| `STT_SEGMENT_SECONDS` | `120` | Audio is transcribed in chunks of this length |
| `STT_CONVERSATION_GAP_SECONDS` | `90` | A silence this long starts a new conversation |
| `FORWARD_WEBHOOK_URL` | – | Where the STT server sends finished segments (usually the API's `/omi/transcript`) |
| `STT_TOKEN` | *(required for the STT server)* | Required `?token=` on the WebSocket. The STT server refuses to start without it. |
| `ALLOW_INSECURE_NO_STT_TOKEN` | `false` | Local experiments only: lets any client connect to the STT server (and spend your Deepgram credit). Logs a strong warning at startup. |
| `MAX_BODY_BYTES` | `5000000` | Larger request bodies get HTTP 413. Related caps (`MAX_SEGMENTS`, `MAX_FIELD_CHARS`, `MAX_REALTIME_SESSIONS`, `MAX_SESSION_SEGMENTS`) are in `.env.example`. |
| `ENRICHMENT_*` | off | Optional title/summary generation, see below |

### Optional: titles and summaries for your own transcripts

Conversations that Omi itself creates arrive with a title and overview. Conversations assembled from raw real-time transcripts (or from the STT server) don't. If you set `ENRICHMENT_BASE_URL` and `ENRICHMENT_MODEL` to any OpenAI-compatible endpoint (OpenAI, a local Ollama or vLLM server, …) the bridge asks it for a title, overview and action items. It is **off by default**; when on, transcript text is sent to that endpoint, so choose it consciously. Failures never block storage.

## Read API

All endpoints need the token: `?token=`, `Authorization: Bearer <token>`, or the `X-API-Token: <token>` header. Prefer a header for your own scripts; the query form exists because Omi's webhook fields are URL-only.

| Endpoint | Description |
|---|---|
| `GET /api/conversations?q=&uid=&limit=&offset=` | List/search, newest first (metadata only) |
| `GET /api/conversations?order=updated_asc&updated_since=<epoch or ISO>&include=transcript,segments,received_at` | Incremental sync for other tools: oldest write first, only rows written after the cursor; `include` adds `transcript_text`, per-speaker `transcript_segments` and/or `received_at` |
| `GET /api/conversations/{id}` | One conversation with transcript segments and action items |
| `GET /api/daily-summaries?uid=&limit=` | Daily summaries |
| `GET /healthz` | Liveness and versions (`version`, `api_version`); no auth, no data |

**API contract.** `api_version` in `/healthz` is the version of this read API that other projects (such as [omi-alterego](https://github.com/ziomik/omi-alterego)) check for compatibility. It only changes when something existing changes incompatibly; new optional parameters and fields do not bump it. To sync incrementally, call with `order=updated_asc&include=transcript,received_at`, then use the `received_at` of the last row as the next `updated_since` (exclusive; re-sending a conversation updates its `received_at`, so edits are picked up too). From 0.2.0 every write gets a `received_at` that is strictly greater than all earlier ones (assigned inside the database write, so concurrent writers cannot land behind a cursor, and there are no ties); timestamps from older versions that happened to be equal are made distinct on startup. `updated_since` must be a finite, non-negative time; with `include=transcript`, `limit` is at most 100. `include=segments` (0.3.0) returns each conversation's `transcript_segments` reduced to the fields `text`, `speaker`, `speakerId`, `is_user`, `start`, `end` (plain types; any other field a sender included stays in the database and is not served), with `limit` at most 50 and at most 2,000 segments per conversation (`transcript_segments_truncated: true` marks a cut). The whitelist applies to this list parameter only: `GET /api/conversations/{id}` (unchanged since 0.1) still returns the stored segments as received.

The original webhook payload is kept in the database (`raw_payload`) so you can re-process it later; it is not returned by the API.

## How the pieces behave

* **Webhooks answer immediately**; storage happens in a background task. Re-sending the same conversation `id` updates it instead of duplicating.
* **Real-time sessions**: segments from `/omi/transcript` are buffered in SQLite per `session_id` (restart-safe). After `SESSION_SILENCE_TIMEOUT` seconds with no new segments the session becomes one conversation. Sessions under 10 characters are discarded.
* **STT chunking**: a pendant session can run for hours, so audio is cut into `STT_SEGMENT_SECONDS` chunks (up to three transcribed in parallel). Each is answered to Omi as `{"segments": [...]}` as soon as it is ready, with timestamps relative to the start of the stream. Chunks that follow each other without a long pause are grouped into the same conversation.
* **`STT_EARLY_ACK=true`** (experimental) replies with an empty segment list on `CloseStream` and delivers transcripts only through the webhook. It exists because answering a long final chunk can take a while after Omi has finished; the default follows the documented protocol.

## Security and privacy

* Authentication is a shared secret compared in constant time; the API **fails closed** (no token → it won't start). `ALLOW_INSECURE_NO_TOKEN=true` exists for local experiments only.
* The STT server **fails closed** too: without `STT_TOKEN` it refuses to start, because an open WebSocket lets anyone use your Deepgram credit and inject transcripts. `ALLOW_INSECURE_NO_STT_TOKEN=true` is an explicit opt-out for local experiments; it logs a strong warning.
* The token travels in the URL because Omi's webhook fields are URL-only. Access logging is therefore disabled in `omi-bridge-api`; keep it off in your reverse proxy as well (see the nginx example). Use a long random token and rotate it if it leaks.
* **Single-tenant by design.** There is one shared token, and whoever holds it can read and write everything. `uid` (and `ALLOWED_UIDS`) labels and filters data from Omi; it is **not** an access-control boundary between users. Run one instance per person.
* **Conversation IDs are chosen by the sender.** Re-posting an existing `id` replaces that conversation (this is what makes retries idempotent), so a token holder can overwrite any stored conversation. This is intended for a single trusted sender; do not hand the token to anyone you would not trust with your data.
* The interactive API docs (`/docs`, `/redoc`) and the schema (`/openapi.json`) are disabled; the only unauthenticated route is `/healthz`.
* Request size is limited: bodies above ~5 MB get HTTP 413, and there are caps on segments per request, text field length, and open real-time sessions (see `MAX_*` in `.env.example`). Your reverse proxy should enforce a limit too (the nginx example does).
* Data at rest is **not encrypted**. Protect the SQLite file with disk encryption and file permissions.
* Audio is sent to **Deepgram** for transcription (and transcript text to your LLM endpoint if you enable enrichment). Read their terms.
* You are storing other people's speech. Recording-consent laws differ by country; you are responsible for complying with them.

## Known limitations

* **Hardware status.** The original design was used daily with a real Omi pendant (firmware 3.0.19) until the device failed. This clean rewrite was not re-run on hardware: it is tested with the simulator and a fake Deepgram backend only, and its payload shapes follow the Omi docs and the author's earlier experience, not new live traffic.
* **Docker**: the Dockerfile and `docker-compose.yml` were built and started with Docker Compose v5.1.4, with fake tokens, and exercised with the simulator (health check, webhook round trip, read API; the audio path is covered by the [omi-selfhost-stack](https://github.com/ziomik/omi-selfhost-stack) end-to-end test). They have not been run with a real Deepgram key or a physical Omi device. Reports welcome.
* **Chunked, not live**: transcripts arrive after each chunk (default two minutes) is transcribed; there are no partial results while someone is speaking.
* **Speaker labels** come from Deepgram diarization (`SPEAKER_00`, `SPEAKER_01`, …). Quality on single-microphone wearable audio is limited and speakers are not identified by name; `is_user` is not set.
* Single-user oriented; no built-in UI, no retention/auto-delete policy, SQLite only.
* The *Audio Bytes* webhook is not implemented.
* Tested on Python 3.12; CI also runs 3.10.

## Roadmap

- [ ] Verification and fixes from real pendant sessions
- [ ] Live (streaming) Deepgram connection for lower latency
- [ ] Optional speaker identification from enrolled voice profiles
- [ ] Retention policy / export (Markdown, JSON)
- [ ] Minimal web UI for browsing conversations
- [ ] Audio Bytes webhook
- [ ] PostgreSQL option

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest -q
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/architecture.md](docs/architecture.md). Having trouble? [docs/troubleshooting.md](docs/troubleshooting.md).

## License

[MIT](LICENSE). Not affiliated with or endorsed by Based Hardware / Omi.
