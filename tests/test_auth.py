import pytest

from omi_bridge.app import create_app
from omi_bridge.config import Settings

from .conftest import AUTH, TOKEN


async def test_healthz_is_public(client):
    assert (await client.get("/healthz")).status_code == 200


async def test_missing_token_rejected(client):
    assert (await client.post("/omi/conversation", json={})).status_code == 401


async def test_wrong_token_rejected(client):
    r = await client.post("/omi/conversation", params={"token": "nope"}, json={})
    assert r.status_code == 401


async def test_query_token_accepted(client):
    r = await client.post("/omi/conversation", params={"token": TOKEN}, json={"id": "a"})
    assert r.status_code == 200


async def test_bearer_token_accepted(client):
    r = await client.post("/omi/conversation", headers=AUTH, json={"id": "b"})
    assert r.status_code == 200


async def test_get_ping_requires_token_too(client):
    assert (await client.get("/omi/conversation")).status_code == 401
    assert (await client.get("/omi/conversation", headers=AUTH)).status_code == 200


async def test_token_with_appended_uid_is_recovered(client):
    # Sender appended "?uid=u1" to a URL that already had ?token=...
    r = await client.post(f"/omi/conversation?token={TOKEN}?uid=u1", json={"id": "quirk"})
    assert r.status_code == 200
    conv = (await client.get("/api/conversations/quirk", headers=AUTH)).json()
    assert conv["uid"] == "u1"


async def test_allowed_uids_enforced(tmp_path, monkeypatch):
    import httpx

    s = Settings(_env_file=None, api_token=TOKEN, allowed_uids="good",
                 database_path=str(tmp_path / "x.db"))
    monkeypatch.setattr("omi_bridge.auth.get_settings", lambda: s)
    app = create_app(s)
    await app.state.db.init()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://t") as c:
        bad = await c.post("/omi/conversation", params={"uid": "evil"}, headers=AUTH, json={})
        good = await c.post("/omi/conversation", params={"uid": "good"}, headers=AUTH, json={})
    assert (bad.status_code, good.status_code) == (403, 200)


def test_refuses_to_start_without_token(tmp_path):
    with pytest.raises(RuntimeError, match="API_TOKEN"):
        create_app(Settings(_env_file=None, database_path=str(tmp_path / "y.db")))


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
async def test_api_docs_and_schema_are_disabled(client, path):
    assert (await client.get(path)).status_code == 404
    assert (await client.get(path, headers=AUTH)).status_code == 404
