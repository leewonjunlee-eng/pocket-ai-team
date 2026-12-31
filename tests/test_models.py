"""Model picker: Hermes hides account-only models (gpt-6.2+, astra) once its 1 h cache is stale, so ask it to refresh."""
import asyncio
import os

os.environ["WEB_PASSWORD"] = "x"
os.environ["SESSION_SECRET"] = "x"

import httpx
import pytest

import app

FULL, STALE = ["gpt-6.3-astra", "gpt-6-sol"], ["gpt-6-sol"]


def payload(models):
    return httpx.Response(200, json={"model": "gpt-6-sol", "provider": "openai-codex", "providers": [
        {"slug": "openai-codex", "authenticated": True, "models": models}]})


def ask(monkeypatch, handler, times=1):
    async def go():
        async with httpx.AsyncClient(base_url="http://hermes", transport=httpx.MockTransport(handler)) as client:
            monkeypatch.setattr(app, "_upstream", client)
            return [(await app.models())["providers"][0]["models"] for _ in range(times)]
    return asyncio.run(go())


@pytest.fixture(autouse=True)
def never_refreshed(monkeypatch):
    monkeypatch.setattr(app, "_models_refreshed", None, raising=False)


def test_refreshes_first_then_uses_the_cache(monkeypatch):
    seen = []

    def hermes(request):
        fresh = request.url.params.get("refresh") == "1"
        seen.append(fresh)
        return payload(FULL if fresh or any(seen) else STALE)
    assert ask(monkeypatch, hermes, 2) == [FULL, FULL]
    assert seen == [True, False]


def test_refreshes_again_before_the_cache_goes_stale(monkeypatch):
    seen = []

    def hermes(request):
        seen.append(request.url.params.get("refresh"))
        return payload(FULL)
    ask(monkeypatch, hermes)
    monkeypatch.setattr(app, "_models_refreshed", app._models_refreshed - app.MODELS_REFRESH_SECONDS - 1)
    ask(monkeypatch, hermes)
    assert seen == ["1", "1"]


@pytest.mark.parametrize("failure", ["error", "slow"])
def test_failed_refresh_falls_back_to_the_cached_list(monkeypatch, failure):
    monkeypatch.setattr(app, "MODELS_REFRESH_TIMEOUT", 0.05, raising=False)

    async def hermes(request):
        if "refresh" not in request.url.params:
            return payload(STALE)
        if failure == "slow":
            await asyncio.sleep(5)
        return httpx.Response(500, json={})
    assert ask(monkeypatch, hermes) == [STALE]
    assert app._models_refreshed is None
