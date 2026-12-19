"""Central configuration, read from environment variables or a `.env` file."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- webhook API ---
    api_token: str = ""
    allow_insecure_no_token: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    database_path: str = "./data/omi_bridge.db"
    allowed_uids: str = ""
    session_silence_timeout: float = 120.0
    session_flush_interval: float = 15.0

    # --- request limits (the API stores whatever it accepts) ---
    max_body_bytes: int = 5_000_000
    max_segments: int = 5_000  # per request; also the cap on events/action items
    max_field_chars: int = 20_000  # text fields longer than this are truncated
    max_realtime_sessions: int = 100  # open (not yet flushed) real-time sessions
    max_session_segments: int = 20_000  # buffered segments per real-time session

    # --- optional LLM enrichment ---
    enrichment_base_url: str = ""
    enrichment_api_key: str = ""
    enrichment_model: str = ""
    enrichment_language: str = "English"

    # --- STT server ---
    stt_host: str = "127.0.0.1"
    stt_port: int = 8767
    deepgram_api_key: str = ""
    deepgram_model: str = "nova-3"
    stt_language: str = "en"
    stt_token: str = ""
    allow_insecure_no_stt_token: bool = False
    stt_segment_seconds: float = 120.0
    stt_conversation_gap_seconds: float = 90.0
    forward_webhook_url: str = ""
    forward_webhook_token: str = ""
    forward_uid: str = "default"
    stt_early_ack: bool = False
    deepgram_url: str = Field(default="https://api.deepgram.com/v1/listen")

    log_level: str = "INFO"

    @property
    def allowed_uid_set(self) -> set[str]:
        return {u.strip() for u in self.allowed_uids.split(",") if u.strip()}

    @property
    def enrichment_enabled(self) -> bool:
        return bool(self.enrichment_base_url and self.enrichment_model)


@lru_cache
def get_settings() -> Settings:
    return Settings()
