"""Backend checks against fake_hermes (in-process, no network).  Run: pytest -q"""
import os

os.environ.update(WEB_PASSWORD="pw", SESSION_SECRET="test-secret", COOKIE_SECURE="0", HERMES_API_KEY="dev-key")

import httpx
import pytest

import app as backend
import fake_hermes

CSRF = {"X-Requested-With": "hermes-web"}


@pytest.fixture
def client():
    backend._upstream = httpx.AsyncClient(transport=httpx.ASGITransport(app=fake_hermes.app), base_url="http://hermes",
                                          headers={"Authorization": "Bearer dev-key"})
    backend._login_failures.clear()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url="http://web")


async def _login(c: httpx.AsyncClient) -> None:
    assert (await c.post("/api/login", json={"password": "pw"}, headers=CSRF)).status_code == 204


async def test_api_requires_login(client):
    async with client as c:
        assert (await c.get("/api/sessions")).status_code == 401
        assert (await c.post("/api/login", json={"password": "pw"})).status_code == 403  # no CSRF header


async def test_login_lockout(client):
    async with client as c:
        for _ in range(backend.LOGIN_MAX_FAILURES):
            assert (await c.post("/api/login", json={"password": "no"}, headers=CSRF)).status_code == 401
        assert (await c.post("/api/login", json={"password": "pw"}, headers=CSRF)).status_code == 429


async def test_chat_roundtrip(client):
    async with client as c:
        await _login(c)
        sid = (await c.post("/api/sessions", json={"title": "t"}, headers=CSRF)).json()["session"]["id"]
        stream = await c.post(f"/api/sessions/{sid}/chat/stream", json={"message": "안녕"}, headers=CSRF)
        assert "event: assistant.completed" in stream.text and "event: done" in stream.text
        rows = (await c.get(f"/api/sessions/{sid}/messages")).json()["data"]
        assert [r["role"] for r in rows] == ["user", "assistant"]
        assert (await c.get("/api/sessions/..%2Fetc/messages")).status_code in (400, 404)


async def test_bad_upstream_key_is_not_401(client):
    backend._upstream = httpx.AsyncClient(transport=httpx.ASGITransport(app=fake_hermes.app), base_url="http://hermes")
    async with client as c:
        await _login(c)
        assert (await c.get("/api/sessions")).status_code == 502


async def test_dot_ids_rejected(client):
    async with client as c:
        await _login(c)
        assert backend.ID_RE.fullmatch("..") is None and backend.ID_RE.fullmatch(".") is None
        assert (await c.post("/api/runs/../approval", json={"choice": "once"}, headers=CSRF)).status_code in (400, 404, 405)


async def test_model_lock_and_reasoning_mapping(client):
    async with client as c:
        await _login(c)
        models = (await c.get("/api/models")).json()
        assert models["current"]["provider"] == "openai-codex" and "capabilities" not in models["providers"][0]
        assert backend._model_options({"model": "m", "provider": "p", "reasoning_effort": "off"}) == {
            "model": "m", "provider": "p", "model_options": {"reasoning": {"enabled": False}}}
        sid = (await c.post("/api/sessions", json={"model": "gpt-6.3-astra", "provider": "openai-codex"},
                            headers=CSRF)).json()["session"]["id"]
        assert (await c.get(f"/api/sessions/{sid}")).json()["session"]["model"] == "gpt-6.3-astra"
        assert (await c.post(f"/api/sessions/{sid}/model", json={"model": "x"}, headers=CSRF)).status_code == 400


async def test_image_parts_validated(client):
    async with client as c:
        await _login(c)
        sid = (await c.post("/api/sessions", json={}, headers=CSRF)).json()["session"]["id"]
        url = f"/api/sessions/{sid}/chat/stream"
        good = [{"type": "text", "text": "봐"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
        bad = [{"type": "image_url", "image_url": {"url": "https://evil.example/x.png"}}]
        assert "[이미지 1장]" in (await c.post(url, json={"message": good}, headers=CSRF)).text
        assert (await c.post(url, json={"message": bad}, headers=CSRF)).status_code == 400
        too_big = {"Content-Length": str(backend.MAX_BODY_BYTES + 1)} | CSRF
        assert (await c.post(url, content=b"{}", headers=too_big)).status_code == 413


async def test_jobs_and_session_flags(client):
    async with client as c:
        await _login(c)
        assert (await c.post("/api/jobs", json={"name": "a"}, headers=CSRF)).status_code == 400
        job = (await c.post("/api/jobs", json={"name": "a", "prompt": "p", "schedule": "0 9 * * *"},
                            headers=CSRF)).json()["job"]
        assert job["deliver"] == backend.JOB_DELIVER
        assert (await c.post(f"/api/jobs/{job['id']}/pause", headers=CSRF)).json()["job"]["state"] == "paused"
        assert (await c.post(f"/api/jobs/{job['id']}/explode", headers=CSRF)).status_code == 400
        sid = (await c.post("/api/sessions", json={"title": "t"}, headers=CSRF)).json()["session"]["id"]
        flagged = (await c.patch(f"/api/sessions/{sid}", json={"pinned": True, "evil": 1}, headers=CSRF)).json()
        assert flagged["session"]["pinned"] is True and "evil" not in flagged["session"]
        assert (await c.post(f"/api/sessions/{sid}/fork", json={}, headers=CSRF)).status_code == 201
