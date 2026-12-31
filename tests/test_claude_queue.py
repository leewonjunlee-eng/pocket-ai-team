import asyncio

import claude_agent_sdk as sdk
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import claude_chat as chat


class FakeClaude:
    asked, gate, fail = [], None, False

    def __init__(self, options): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *exc): pass
    async def interrupt(self): FakeClaude.gate.set()
    async def query(self, text): FakeClaude.asked.append(text)

    async def receive_response(self):
        await FakeClaude.gate.wait()
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=FakeClaude.fail, num_turns=1, session_id="s", result="x")


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(chat.sdk, "ClaudeSDKClient", FakeClaude)
    monkeypatch.setattr(chat, "_runs", {})
    FakeClaude.asked, FakeClaude.fail = [], False
    app = FastAPI()
    app.include_router(chat.router)

    @app.post("/finish")
    async def finish(): FakeClaude.gate.set()

    @app.on_event("startup")
    async def gate(): FakeClaude.gate = asyncio.Event()
    with TestClient(app) as client:
        client.run = client.post("/api/claude/runs", json={"message": "첫째"}).json()["id"]
        client.url = f"/api/claude/runs/{client.run}"
        yield client


def events(web):
    return [line[7:] for line in web.get(web.url + "/stream").text.splitlines() if line.startswith("event: ")]


def test_waiting_messages_are_answered_in_order(web):
    for text in ("둘째", "취소할 것", "셋째"):
        assert web.post(web.url + "/queue", json={"message": text}).status_code == 201
    drop = chat._runs[web.run].queue[1]["id"]
    assert web.post(f"{web.url}/queue/{drop}/cancel").status_code == 200
    assert web.post(f"{web.url}/queue/{drop}/cancel").status_code == 409
    web.post("/finish")
    seen = events(web)
    assert FakeClaude.asked == ["첫째", "둘째", "셋째"]
    assert seen.count("user.message") == 2 and seen[-2:] == ["run.completed", "done"]
    assert web.post(web.url + "/queue", json={"message": "늦음"}).status_code == 409


def test_stop_does_not_go_on_with_the_queue(web):
    web.post(web.url + "/queue", json={"message": "둘째"})
    web.post(web.url + "/stop")
    assert "run.cancelled" in events(web) and FakeClaude.asked == ["첫째"]
    assert [q["text"] for q in chat._runs[web.run].queue] == ["둘째"]  # the page puts it back into the input


def test_a_failed_turn_keeps_the_rest_unsent(web):
    FakeClaude.fail = True
    web.post(web.url + "/queue", json={"message": "둘째"})
    web.post("/finish")
    assert "run.failed" in events(web) and FakeClaude.asked == ["첫째"]


@pytest.mark.parametrize("tool, args, allowed", [("Bash", {"command": "rm x"}, False), ("Write", {"file_path": str(chat.ROOT / "a.txt"), "content": "x"}, True)])
async def test_edits_never_lets_a_command_through(monkeypatch, tool, args, allowed):
    async def quiet(*_): pass
    monkeypatch.setattr(chat, "alert", quiet)
    monkeypatch.setattr(chat, "_modes", {})
    run = chat.Run(id="r", session="s", message="", model="", base=0)
    waiting = asyncio.create_task(chat.approve(run, tool, args, sdk.ToolPermissionContext()))
    while not run.pending:
        await asyncio.sleep(0)
    next(iter(run.pending.values())).set_result("edits")
    assert isinstance(await waiting, sdk.PermissionResultAllow if allowed else sdk.PermissionResultDeny)
    assert chat._modes.get("s", "ask") == ("edits" if allowed else "ask")


async def test_a_run_stopped_while_starting_sends_nothing(monkeypatch):
    monkeypatch.setattr(chat.sdk, "ClaudeSDKClient", FakeClaude)
    FakeClaude.asked = []
    run = chat.Run(id="r", session="s", message="잘못 보낸 말", model=chat.MODEL, base=0, stopping=True)
    await asyncio.wait_for(chat.work(run, False), 5)
    assert not FakeClaude.asked
