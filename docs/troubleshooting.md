# Troubleshooting

**The API exits with "API_TOKEN is not set".**
Set `API_TOKEN` in `.env`. For throw-away local tests only: `ALLOW_INSECURE_NO_TOKEN=true`.

**The STT server exits with "STT_TOKEN is not set".**
Set `STT_TOKEN` in `.env` (any long random string) and connect with `wss://…/?token=<STT_TOKEN>`. For throw-away local tests only: `ALLOW_INSECURE_NO_STT_TOKEN=true`. With Docker, the `stt` container stops until the token is set.

**Omi shows a webhook error / I get 401.**
Check the URL contains `?token=<API_TOKEN>` exactly. Test it: `curl "https://bridge.example.com/omi/conversation?token=<API_TOKEN>"` should return `{"status":"ok",...}`.

**403 "uid not allowed".** `ALLOWED_UIDS` is set and does not contain the uid Omi sends. Add it or clear the setting.

**Webhooks return 200 but nothing is in the database.**
Real-time transcripts become conversations only after `SESSION_SILENCE_TIMEOUT` seconds of quiet (default 120). Conversation webhooks are stored within moments; check `docker compose logs api` / the process output for errors, and `GET /api/conversations`.

**STT: "DEEPGRAM_API_KEY is not set" or `transcription failed` in the logs.**
Set the key; a `401`/`402` from Deepgram means an invalid key or no credit. `STT_LANGUAGE` must be a language supported by the chosen model (`multi` for mixed-language speech).

**STT: Omi connects but I get no transcripts.**
First frame RMS is logged when audio starts: `RMS=0` means the app is streaming silence. Then confirm the chunk length: nothing is returned before `STT_SEGMENT_SECONDS` of audio or `CloseStream`. Try `STT_SEGMENT_SECONDS=30` while debugging.

**WebSocket drops through a reverse proxy.**
Enable WebSocket upgrade and long timeouts (see `docs/nginx.example.conf`). The Omi docs state a connection is closed after 90 s without activity.

**Segments reach the STT server but not the database.**
`FORWARD_WEBHOOK_URL` and `FORWARD_WEBHOOK_TOKEN` (same as `API_TOKEN`) must be set on the STT process. Look for `forwarded N segment(s): HTTP 200` in its log.

**Speaker labels look wrong.**
They come from Deepgram diarization, which is weak on single-microphone audio. See the roadmap.
