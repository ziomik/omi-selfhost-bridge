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


async def test_allowed_uids_enforced(tmp_path):
    import httpx

    s = Settings(_env_file=None, api_token=TOKEN, allowed_uids="good",
                 database_path=str(tmp_path / "x.db"))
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


async def test_auth_uses_the_settings_passed_to_create_app_not_the_environment(
    tmp_path, monkeypatch
):
    import httpx

    from omi_bridge import config

    monkeypatch.setenv("API_TOKEN", "env-token")
    monkeypatch.setenv("ALLOWED_UIDS", "only-env-uid")
    config.get_settings.cache_clear()
    try:
        s = Settings(_env_file=None, api_token=TOKEN, allowed_uids="",
                     database_path=str(tmp_path / "z.db"))
        app = create_app(s)
        await app.state.db.init()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t") as c:
            ok = await c.post("/omi/conversation", params={"uid": "someone"},
                              headers=AUTH, json={})
            env = await c.post("/omi/conversation", params={"uid": "someone"},
                               headers={"Authorization": "Bearer env-token"}, json={})
    finally:
        config.get_settings.cache_clear()
    assert (ok.status_code, env.status_code) == (200, 401)


async def test_x_api_token_header_is_accepted(client):
    ok = await client.get("/api/conversations", headers={"X-API-Token": TOKEN})
    bad = await client.get("/api/conversations", headers={"X-API-Token": "nope"})
    assert (ok.status_code, bad.status_code) == (200, 401)


async def test_conversation_id_chosen_by_sender_overwrites(client):
    # Documented behaviour (README "Security and privacy"): same id = replace.
    for title in ("first", "second"):
        await client.post("/omi/conversation", headers=AUTH,
                          json={"id": "same", "structured": {"title": title}})
    listing = (await client.get("/api/conversations", headers=AUTH)).json()
    assert [(c["id"], c["title"]) for c in listing] == [("same", "second")]
