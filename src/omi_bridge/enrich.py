"""Optional LLM enrichment through any OpenAI-compatible chat endpoint.

Disabled unless ``ENRICHMENT_BASE_URL`` and ``ENRICHMENT_MODEL`` are set. It is
only used for conversations assembled from raw real-time transcripts, which
arrive without the title/overview that Omi's own pipeline would add. When it is
enabled, the transcript text is sent to the configured endpoint, so point it at
a provider you trust (or a local server such as Ollama).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)

PROMPT = """You summarise a transcript of a spoken conversation.
Reply with ONLY a JSON object, no prose, with these keys:
  "title": short title (max 8 words),
  "overview": 1-3 sentence summary,
  "emoji": a single emoji,
  "category": one lowercase word (e.g. work, personal, health, other),
  "action_items": list of short strings (may be empty).
Write title and overview in {language}.

Transcript:
{transcript}
"""

MAX_TRANSCRIPT_CHARS = 24_000


def extract_json(text: str) -> dict[str, Any]:
    """Parse a JSON object out of a model reply (tolerates code fences)."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]+?)\s*```", text)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


async def enrich_transcript(
    settings: Settings, transcript: str, client: httpx.AsyncClient | None = None
) -> dict[str, Any]:
    """Return title/overview/emoji/category/action_items, or ``{}`` on any failure."""
    if not settings.enrichment_enabled or not transcript.strip():
        return {}
    url = settings.enrichment_base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.enrichment_api_key:
        headers["Authorization"] = f"Bearer {settings.enrichment_api_key}"
    payload = {
        "model": settings.enrichment_model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "user",
                "content": PROMPT.format(
                    language=settings.enrichment_language,
                    transcript=transcript[:MAX_TRANSCRIPT_CHARS],
                ),
            }
        ],
    }
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=60.0)
    try:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return extract_json(content)
    except Exception as exc:  # enrichment must never break ingestion
        log.warning("Enrichment failed (%s); storing the raw transcript only", type(exc).__name__)
        return {}
    finally:
        if own_client:
            await client.aclose()
