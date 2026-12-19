# Architecture

## Modules

| Module | Role |
|---|---|
| `omi_bridge/app.py` | FastAPI app: webhooks (`/omi/*`), read API (`/api/*`), `/healthz` |
| `omi_bridge/auth.py` | Constant-time shared-secret check; recovers `uid` from the `token=SECRET?uid=…` form; fail-closed startup check |
| `omi_bridge/payloads.py` | Tolerant normalisation of Omi payloads (pure functions) |
| `omi_bridge/db.py` | SQLite access (aiosqlite): conversations, daily summaries, buffered real-time segments |
| `omi_bridge/sessions.py` | Turns silent real-time sessions into conversations (background loop) |
| `omi_bridge/enrich.py` | Optional OpenAI-compatible title/summary generation |
| `omi_bridge/stt/server.py` | WebSocket server implementing Omi's custom-STT protocol |
| `omi_bridge/stt/deepgram.py` | Deepgram call for one raw PCM chunk |
| `omi_bridge/stt/segmenting.py` | Utterance → segment conversion and conversation grouping (pure) |
| `omi_bridge/simulator.py` | Sample payloads, audio streamer, fake Deepgram backend |

## Data flow: custom STT

```mermaid
sequenceDiagram
    participant App as Omi app
    participant STT as omi-bridge-stt
    participant DG as Deepgram
    participant API as omi-bridge-api
    App->>STT: binary PCM16 frames (continuous)
    Note over STT: buffer until STT_SEGMENT_SECONDS
    STT->>DG: POST chunk (linear16, 16 kHz)
    DG-->>STT: utterances + speaker ids
    STT-->>App: {"segments": [...]} (session-relative times)
    STT->>API: POST /omi/transcript (Bearer token)
    Note over API: buffer by session_id
    App->>STT: {"type": "CloseStream"}
    STT->>DG: final chunk
    STT-->>App: {"segments": [...]}; close(1000)
    Note over API: after SESSION_SILENCE_TIMEOUT s of quiet
    API->>API: flush session → conversation row (+ optional LLM title)
```

Transcription of several chunks may run in parallel, but grouping and forwarding follow chunk order, so conversation boundaries are computed on the real timeline.

## Storage

SQLite in WAL mode, three tables: `conversations`, `daily_summaries`, `realtime_segments` (a transient buffer). Conversation ids come from Omi (`id`), so re-delivery is an upsert. Buffered segments are deleted in the same transaction that stores the resulting conversation.

## Design choices

* **No audio is stored.** Audio exists in memory only while a chunk is being transcribed.
* **Raw PCM straight to Deepgram** (`encoding=linear16`), so no ffmpeg or WAV container is needed.
* **Parsing is tolerant** because a sender that gets errors may retry or disable a webhook.

## Trust model

* One shared token (`API_TOKEN`) guards the webhooks and the read API; it is accepted as `?token=`, `Authorization: Bearer` or `X-API-Token`.
* The bridge is single-tenant: `uid` labels and filters data, it does not separate users.
* Conversation IDs come from the sender and are upserted, so re-sending an ID overwrites the stored conversation.
