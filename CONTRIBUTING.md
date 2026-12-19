# Contributing

Thanks for helping! This is a small project; keep changes focused.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest -q
```

No API keys or devices are needed: tests use `httpx.MockTransport` for Deepgram/LLM calls and the in-repo simulator for payloads.

## Guidelines

* **Tests first for behaviour changes.** Anything parsing Omi payloads should get a test with a payload shaped like the [official docs](https://docs.omi.me/doc/developer/apps/Integrations).
* Keep parsing **tolerant** (accept unknown fields, default missing ones) and handlers **fast** (respond, then work in the background).
* Never log tokens, audio or transcript text at INFO level.
* Style: `ruff check .` must pass (line length 100).
* Real-device reports are the most valuable contribution right now: open an issue with the Omi app version, what you configured and (redacted) logs.

## Pull requests

Describe the problem, the change, and how you tested it. Mention anything you could only test with the simulator.

## Security

Please report vulnerabilities privately (GitHub "Report a vulnerability") rather than in a public issue.
