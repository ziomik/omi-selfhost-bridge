# Changelog

## 0.2.0 – 2026-12-19
Additive read-API changes for incremental sync by other tools; nothing existing changes meaning and defaults are unchanged.
- `GET /healthz` also returns `api_version` (integer contract version, currently 1).
- `GET /api/conversations`: new optional `updated_since` (epoch or ISO 8601, exclusive; must be finite and non-negative), `order=updated_asc` (sort by last write; always includes `received_at`) and `include=transcript,received_at`. With `include=transcript`, `limit` is at most 100.
- `received_at` is now strictly increasing per write (assigned inside the write statement), so a client cursor can never skip rows; legacy duplicate timestamps are repaired at startup.

## 0.1.0 – unreleased
- Webhook API: conversation, daily summary, real-time transcript; SQLite storage; token auth; read API.
- Real-time sessions buffered in SQLite and flushed into conversations after silence.
- Custom STT WebSocket server backed by Deepgram: chunking, ordered replies, conversation grouping, optional forwarding to the API.
- Optional LLM enrichment (OpenAI-compatible endpoint), off by default.
- Omi simulator and fake Deepgram backend for testing without hardware.
- Docker image, docker-compose, nginx example, CI.
- Hardening from review: STT server fails closed without `STT_TOKEN`; request body/segment/field/session limits; `/docs` and `/openapi.json` disabled; auth uses the app's own Settings; unexpected JSON types are stored as text.
