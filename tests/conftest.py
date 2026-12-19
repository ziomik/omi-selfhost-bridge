from __future__ import annotations

import httpx
import pytest

from omi_bridge import config
from omi_bridge.app import create_app
from omi_bridge.config import Settings

TOKEN = "test-token-123"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        api_token=TOKEN,
        database_path=str(tmp_path / "test.db"),
        session_silence_timeout=0,
    )


@pytest.fixture(autouse=True)
def _patch_settings(settings, monkeypatch):
    """Make `get_settings()` (used by auth dependencies) return the test settings."""
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr("omi_bridge.auth.get_settings", lambda: settings)


@pytest.fixture
async def app(settings):
    application = create_app(settings)
    await application.state.db.init()
    return application


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


AUTH = {"Authorization": f"Bearer {TOKEN}"}
