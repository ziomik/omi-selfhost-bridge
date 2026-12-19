# Changelog

## 0.1.0 – unreleased
- Webhook API: conversation, daily summary, real-time transcript; SQLite storage; token auth; read API.
- Real-time sessions buffered in SQLite and flushed into conversations after silence.
- Custom STT WebSocket server backed by Deepgram: chunking, ordered replies, conversation grouping, optional forwarding to the API.
- Optional LLM enrichment (OpenAI-compatible endpoint), off by default.
- Omi simulator and fake Deepgram backend for testing without hardware.
- Docker image, docker-compose, nginx example, CI.
- Hardening from review: STT server fails closed without `STT_TOKEN`; request body/segment/field/session limits; `/docs` and `/openapi.json` disabled; auth uses the app's own Settings; unexpected JSON types are stored as text.
