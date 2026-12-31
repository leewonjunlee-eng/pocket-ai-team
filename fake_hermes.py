"""Stand-in for the Hermes API Server, for local UI work and tests (no LLM, no Hermes install).

Run:  uvicorn fake_hermes:app --port 8642     (then start app.py with HERMES_API_KEY=dev-key)
Mirrors only the routes/event names app.py uses; real shapes: hermes gateway/platforms/api_server*.py.
Message tricks: include "승인" → approval card, "오래" → slow 20 s reply (test stop/steer/reconnect).
"""
import asyncio
import json
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

API_KEY = "dev-key"
app = FastAPI()
sessions: dict[str, dict] = {}
messages: dict[str, list[dict]] = {}
runs: dict[str, dict] = {}
jobs: dict[str, dict] = {}
current = {"model": "gpt-6.2-sol", "provider": "openai-codex"}


@app.middleware("http")
async def require_key(request: Request, call_next):
    if request.headers.get("authorization") != f"Bearer {API_KEY}":
        return JSONResponse({"error": {"message": "Invalid gateway API key"}}, status_code=401)
    return await call_next(request)


def _missing(table: dict, key: str) -> JSONResponse | None:
    return None if key in table else JSONResponse({"error": {"message": "not found"}}, status_code=404)


def _new_session(title: str | None, model: str | None = None, parent: str | None = None) -> dict:
    sid = f"api_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    sessions[sid] = {"id": sid, "title": title, "model": model or current["model"], "last_active": time.time(),
                     "started_at": time.time(), "pinned": False, "archived": False, "message_count": 0,
                     "input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0, "parent_session_id": parent}
    messages[sid] = []
    return sessions[sid]


@app.get("/health/detailed")
async def health():
    return {"status": "ok", "version": "fake", "readiness": {"checks": {"background_queues": {"active_api_runs": 0}}},
            "platforms": {"telegram": {"state": "connected"}, "api_server": {"state": "connected"}}}


@app.get("/api/model/options")
async def model_options():
    return {**current, "providers": [
        {"slug": "openai-codex", "name": "OpenAI Codex", "is_current": True, "authenticated": True,
         "models": ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra"], "free_tier": False, "capabilities": {}},
        {"slug": "openrouter", "name": "OpenRouter", "is_current": False, "authenticated": True,
         "models": ["thinkingmachines/inkling:free"], "free_tier": True},
        {"slug": "nous", "name": "Nous Portal", "is_current": False, "authenticated": False, "models": []}]}


@app.get("/v1/skills")
async def skills():
    return {"object": "list", "data": [{"name": "web-research", "description": "Search the web", "category": None},
                                       {"name": "docx", "description": "Word documents", "category": "productivity"}]}


@app.get("/v1/toolsets")
async def toolsets():
    return {"object": "list", "data": [{"name": "web", "label": "Web", "description": "web_search",
                                        "enabled": True, "configured": True, "tools": ["web_search"]}]}


@app.get("/api/sessions")
async def list_sessions():
    rows = sorted(sessions.values(), key=lambda s: (not s["pinned"], -s["last_active"]))
    return {"object": "list", "data": rows}


@app.post("/api/sessions")
async def create_session(request: Request):
    body = await request.json()
    return JSONResponse({"session": _new_session(body.get("title"), body.get("model"))}, status_code=201)


@app.get("/api/sessions/{sid}")
async def get_session(sid: str):
    return _missing(sessions, sid) or {"session": sessions[sid]}


@app.patch("/api/sessions/{sid}")
async def update(sid: str, request: Request):
    if err := _missing(sessions, sid):
        return err
    sessions[sid] = {**sessions[sid], **await request.json()}
    return {"session": sessions[sid]}


@app.delete("/api/sessions/{sid}")
async def delete(sid: str):
    if err := _missing(sessions, sid):
        return err
    sessions.pop(sid)
    messages.pop(sid)
    return {"deleted": True}


@app.post("/api/sessions/{sid}/fork")
async def fork(sid: str, request: Request):
    if err := _missing(sessions, sid):
        return err
    title = (await request.json()).get("title") or f"{sessions[sid]['title']} (fork)"
    copy = _new_session(title, sessions[sid]["model"], parent=sid)
    messages[copy["id"]] = [dict(m) for m in messages[sid]]
    return JSONResponse({"session": copy}, status_code=201)


@app.post("/api/sessions/{sid}/model")
async def lock_model(sid: str, request: Request):
    if err := _missing(sessions, sid):
        return err
    body = await request.json()
    sessions[sid] = {**sessions[sid], "model": body["model"]}
    return {"session_id": sid, "model_lock": {"model": body["model"], "provider": body.get("provider")}}


@app.get("/api/sessions/{sid}/messages")
async def get_messages(sid: str):
    return _missing(sessions, sid) or {"object": "list", "session_id": sid, "data": messages[sid]}


@app.get("/v1/runs/{run_id}")
async def run_status(run_id: str):
    return _missing(runs, run_id) or runs[run_id]


@app.post("/v1/runs/{run_id}/stop")
async def stop(run_id: str):
    if err := _missing(runs, run_id):
        return err
    runs[run_id]["status"] = "cancelled"
    return runs[run_id]


@app.post("/v1/runs/{run_id}/steer")
async def steer(run_id: str, request: Request):
    if err := _missing(runs, run_id):
        return err
    runs[run_id].setdefault("steers", []).append((await request.json())["input"])
    return {"run_id": run_id, "accepted": True}


@app.post("/v1/runs/{run_id}/approval")
async def approval(run_id: str, request: Request):
    return {"run_id": run_id, "choice": (await request.json()).get("choice")}


@app.get("/api/jobs")
async def list_jobs():
    return {"jobs": list(jobs.values())}


@app.post("/api/jobs")
async def create_job(request: Request):
    body = await request.json()
    jid = uuid.uuid4().hex[:12]
    jobs[jid] = {"id": jid, "enabled": True, "state": "scheduled", "schedule_display": body["schedule"],
                 "next_run_at": None, "last_run_at": None, "last_status": None, "last_error": None, **body}
    return {"job": jobs[jid]}


@app.patch("/api/jobs/{jid}")
async def update_job(jid: str, request: Request):
    if err := _missing(jobs, jid):
        return err
    jobs[jid] = {**jobs[jid], **await request.json()}
    return {"job": jobs[jid]}


@app.delete("/api/jobs/{jid}")
async def delete_job(jid: str):
    return _missing(jobs, jid) or {"deleted": jobs.pop(jid)["id"]}


@app.post("/api/jobs/{jid}/{action}")
async def job_action(jid: str, action: str):
    if err := _missing(jobs, jid):
        return err
    state = {"pause": ("paused", False), "resume": ("scheduled", True), "run": ("running", True)}[action]
    jobs[jid] = {**jobs[jid], "state": state[0], "enabled": state[1]}
    return {"job": jobs[jid]}


def _frame(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _text_of(message: str | list) -> str:
    if isinstance(message, str):
        return message
    return " ".join(p.get("text", "") for p in message if p.get("type") == "text") + \
        f" [이미지 {sum(p.get('type') == 'image_url' for p in message)}장]"


@app.post("/api/sessions/{sid}/chat/stream")
async def chat_stream(sid: str, request: Request):
    if err := _missing(sessions, sid):
        return err
    message = (await request.json())["message"]
    text = _text_of(message)
    reply = f"**에코** ({sessions[sid]['model']}): {text}\n\n```python\nprint('hello')\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    run_id, mid = f"run_{uuid.uuid4().hex}", f"msg_{uuid.uuid4().hex}"
    runs[run_id] = {"run_id": run_id, "status": "running", "session_id": sid}
    ids = {"session_id": sid, "run_id": run_id}
    delay = 20 / max(len(reply) // 8, 1) if "오래" in text else 0.03

    async def events():
        messages[sid].append({"id": uuid.uuid4().hex, "role": "user", "content": message, "timestamp": time.time()})
        yield _frame("run.started", {**ids, "user_message": {"role": "user", "content": message},
                                     "runtime": {"model": sessions[sid]["model"], "provider": "openai-codex"}})
        yield _frame("message.started", {**ids, "message": {"id": mid, "role": "assistant"}})
        yield _frame("tool.progress", {**ids, "message_id": mid, "tool_name": "_thinking", "delta": "생각 중…"})
        yield _frame("tool.started", {**ids, "message_id": mid, "tool_name": "web_search", "preview": "검색"})
        yield _frame("tool.completed", {**ids, "message_id": mid, "tool_name": "web_search", "preview": "검색"})
        if "승인" in text:
            yield _frame("approval.request", {**ids, "choices": ["once", "session", "deny"],
                                              "command": "rm -rf /tmp/x", "description": "위험한 명령"})
        for i in range(0, len(reply), 8):
            if runs[run_id]["status"] == "cancelled":
                yield _frame("run.cancelled", {**ids, "message_id": mid})
                yield _frame("done", ids)
                return
            await asyncio.sleep(delay)
            yield _frame("assistant.delta", {**ids, "message_id": mid, "delta": reply[i:i + 8]})
        messages[sid].append({"id": mid, "role": "assistant", "content": reply, "timestamp": time.time()})
        sessions[sid] = {**sessions[sid], "last_active": time.time(), "message_count": len(messages[sid]),
                         "input_tokens": sessions[sid]["input_tokens"] + 100, "output_tokens": sessions[sid]["output_tokens"] + 20}
        runs[run_id]["status"] = "completed"
        yield _frame("assistant.completed", {**ids, "message_id": mid, "content": reply})
        yield _frame("run.completed", {**ids, "message_id": mid, "usage": {"input_tokens": 100, "output_tokens": 20}})
        yield _frame("done", ids)

    return StreamingResponse(events(), media_type="text/event-stream")
