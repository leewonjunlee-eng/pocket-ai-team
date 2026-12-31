"""Hermes web chat v1: password login + a thin proxy to the Hermes API Server + static UI.

Run:  WEB_PASSWORD=... SESSION_SECRET=... HERMES_API_KEY=... uvicorn app:app --host 127.0.0.1 --port 8080
Contract with the browser: API.md. Upstream routes: Hermes gateway/platforms/api_server.py.
"""
import asyncio
import json
import os
import re
import secrets
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

import claude_chat
import tasks
import works_web


def _required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"환경변수 {name}가 필요합니다 (README 참고)")
    return value


HERMES_BASE = os.environ.get("HERMES_API_BASE", "http://127.0.0.1:8642").rstrip("/")
HERMES_KEY = os.environ.get("HERMES_API_KEY", "")
WEB_PASSWORD = _required_env("WEB_PASSWORD")
SESSION_SECRET = _required_env("SESSION_SECRET")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") != "0"  # set 0 only for http://localhost dev

SESSION_MAX_AGE = 7 * 24 * 3600
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60
CSRF_HEADER, CSRF_VALUE = "x-requested-with", "hermes-web"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")  # ends up in upstream URL paths: no "..", no "/"
STATIC_DIR = Path(__file__).parent / "static"
JOB_DELIVER = os.environ.get("JOB_DELIVER", "local")  # where web-created cron jobs send results, e.g. telegram:<chat_id>
REASONING_EFFORTS = ("low", "medium", "high")
MODELS_REFRESH_SECONDS = 50 * 60  # Hermes' own model cache goes stale after 60 min
MODELS_REFRESH_TIMEOUT = 8  # usually ~1.3 s
MAX_TEXT_CHARS = 60_000
MAX_IMAGES = 6
MAX_BODY_BYTES = 10_000_000  # Hermes rejects bigger requests anyway
MAX_IMAGE_URL_CHARS = 7_000_000  # ~5 MB image as base64
IMAGE_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_upstream = httpx.AsyncClient(
    base_url=HERMES_BASE,
    headers={"Authorization": f"Bearer {HERMES_KEY}"} if HERMES_KEY else {},
    timeout=httpx.Timeout(30.0),
)
STREAM_TIMEOUT = httpx.Timeout(30.0, read=None)  # agent turns can run for minutes; Hermes sends keepalives
# ponytail: one global failure counter (single-user app); per-IP buckets if it ever gets more users
_login_failures: list[float] = []
_background: set[asyncio.Task] = set()


def _error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"message": message}}, status_code=status)


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.scope["path"]  # not request.url: that one is rebuilt from the Host header
    if path.startswith("/api/"):
        limit = claude_chat.photos.MAX_BYTES if path == "/api/claude/photos" else MAX_BODY_BYTES
        if int(request.headers.get("content-length") or 0) > limit:
            return _error("요청이 너무 큽니다" if limit > MAX_BODY_BYTES else "요청이 너무 큽니다 (첨부 합계 9MB 이하)", 413)
        if request.method != "GET" and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
            return _error("CSRF header missing", 403)
        if path != "/api/login" and not request.session.get("auth"):
            return _error("로그인이 필요합니다", 401)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault("Cache-Control", "no-cache")  # JS modules carry no version: always revalidate (ETag)
    return response


# Added after `guard` so it wraps it: the session is decoded before the guard reads it.
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET, max_age=SESSION_MAX_AGE,
                   same_site="strict", https_only=COOKIE_SECURE)


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


@app.post("/api/login")
async def login(request: Request):
    password = (await _json_body(request)).get("password")
    # No await between the check and the append below, so concurrent attempts can't slip past the limit.
    now = time.time()
    _login_failures[:] = [t for t in _login_failures if now - t < LOGIN_WINDOW_SECONDS]
    if len(_login_failures) >= LOGIN_MAX_FAILURES:
        return _error("로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요", 429)
    if not isinstance(password, str) or not secrets.compare_digest(password.encode(), WEB_PASSWORD.encode()):
        _login_failures.append(now)
        return _error("비밀번호가 틀렸습니다", 401)
    request.session.clear()
    request.session["auth"] = True
    return Response(status_code=204)


@app.post("/api/logout")
async def logout(request: Request):
    request.session.clear()
    return Response(status_code=204)


@app.get("/api/me")
async def me():
    return {"ok": True}


def _check_id(value: str) -> JSONResponse | None:
    return None if ID_RE.fullmatch(value) else _error("잘못된 id", 400)


async def _forward(method: str, path: str, json: dict | None = None, params: dict | None = None) -> Response:
    try:
        upstream = await _upstream.request(method, path, json=json, params=params)
    except httpx.HTTPError:
        return _error("Hermes에 연결할 수 없습니다", 502)
    if upstream.status_code in (401, 403):
        # Never surface as 401: the browser would think *its* login expired.
        return _error("Hermes가 API 키를 거부했습니다 (HERMES_API_KEY 확인)", 502)
    return Response(upstream.content, status_code=upstream.status_code,
                    media_type=upstream.headers.get("content-type", "application/json"))


def _model_options(body: dict) -> dict:
    """Browser fields → Hermes runtime fields (model lock + reasoning effort)."""
    out = {k: body[k][:120] for k in ("model", "provider") if isinstance(body.get(k), str) and body[k]}
    effort = body.get("reasoning_effort")
    if effort == "off":
        out["model_options"] = {"reasoning": {"enabled": False}}
    elif effort in REASONING_EFFORTS:
        out["model_options"] = {"reasoning": {"enabled": True, "effort": effort}}
    return out


async def _upstream_json(path: str, params: dict | None = None) -> dict | JSONResponse:
    response = await _forward("GET", path, params=params)
    if response.status_code != 200:
        return response
    return json.loads(response.body)


# --- status & catalog ---------------------------------------------------------------------------

@app.get("/api/health")
async def health():
    data = await _upstream_json("/health/detailed")
    if isinstance(data, Response):
        return data
    platforms = {name: (info or {}).get("state") for name, info in (data.get("platforms") or {}).items()}
    checks = (data.get("readiness") or {}).get("checks") or {}
    return {"status": data.get("status"), "version": data.get("version"), "platforms": platforms,
            "active_runs": ((checks.get("background_queues") or {}).get("active_api_runs"))}


_models_refreshed: float | None = None  # time.monotonic() of the last refresh that worked


async def _model_catalog() -> dict | Response:
    """Hermes drops account-only models (newest Codex ones) from a stale cache, so refresh it before it goes stale."""
    global _models_refreshed
    if _models_refreshed is None or time.monotonic() - _models_refreshed > MODELS_REFRESH_SECONDS:
        try:
            data = await asyncio.wait_for(_upstream_json("/api/model/options", {"refresh": "1"}), MODELS_REFRESH_TIMEOUT)
        except asyncio.TimeoutError:
            data = None
        if isinstance(data, dict):
            _models_refreshed = time.monotonic()
            return data
    return await _upstream_json("/api/model/options")


@app.get("/api/models")
async def models():
    data = await _model_catalog()
    if isinstance(data, Response):
        return data
    keep = ("slug", "name", "is_current", "authenticated", "models", "free_tier")
    providers = [{k: p.get(k) for k in keep} for p in data.get("providers") or []]
    return {"current": {"model": data.get("model"), "provider": data.get("provider")}, "providers": providers}


@app.get("/api/skills")
async def skills():
    return await _forward("GET", "/v1/skills")


@app.get("/api/toolsets")
async def toolsets():
    return await _forward("GET", "/v1/toolsets")


# --- sessions ------------------------------------------------------------------------------------

@app.get("/api/sessions")
async def list_sessions():
    return await _forward("GET", "/api/sessions", params={"source": "api_server", "limit": 200})


@app.post("/api/sessions")
async def create_session(request: Request):
    body = await _json_body(request)
    payload = _model_options(body)
    if payload.get("model") and payload.get("provider"):
        payload["require_model_lock"] = True
    if isinstance(body.get("title"), str) and body["title"]:
        payload["title"] = body["title"][:200]
    return await _forward("POST", "/api/sessions", json=payload)


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    if bad := _check_id(session_id):
        return bad
    return await _forward("GET", f"/api/sessions/{session_id}")


@app.patch("/api/sessions/{session_id}")
async def update_session(session_id: str, request: Request):
    if bad := _check_id(session_id):
        return bad
    body = await _json_body(request)
    payload = {k: body[k] for k in ("pinned", "archived") if isinstance(body.get(k), bool)}
    if isinstance(body.get("title"), str):
        payload["title"] = body["title"][:200]
    if not payload:
        return _error("title, pinned, archived 중 하나가 필요합니다", 400)
    return await _forward("PATCH", f"/api/sessions/{session_id}", json=payload)


@app.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str):
    if bad := _check_id(session_id):
        return bad
    return await _forward("DELETE", f"/api/sessions/{session_id}")


@app.post("/api/sessions/{session_id}/fork")
async def fork_session(session_id: str, request: Request):
    if bad := _check_id(session_id):
        return bad
    title = (await _json_body(request)).get("title")
    return await _forward("POST", f"/api/sessions/{session_id}/fork",
                          json={"title": title[:200]} if isinstance(title, str) and title else {})


@app.post("/api/sessions/{session_id}/model")
async def lock_model(session_id: str, request: Request):
    if bad := _check_id(session_id):
        return bad
    payload = _model_options(await _json_body(request))
    if not (payload.get("model") and payload.get("provider")):
        return _error("model과 provider가 필요합니다", 400)
    return await _forward("POST", f"/api/sessions/{session_id}/model", json=payload)


@app.get("/api/sessions/{session_id}/messages")
async def session_messages(session_id: str):
    if bad := _check_id(session_id):
        return bad
    return await _forward("GET", f"/api/sessions/{session_id}/messages")


# --- runs ----------------------------------------------------------------------------------------

@app.get("/api/runs/{run_id}")
async def run_status(run_id: str):
    if bad := _check_id(run_id):
        return bad
    return await _forward("GET", f"/v1/runs/{run_id}")


@app.post("/api/runs/{run_id}/stop")
async def stop_run(run_id: str):
    if bad := _check_id(run_id):
        return bad
    return await _forward("POST", f"/v1/runs/{run_id}/stop", json={})


@app.post("/api/runs/{run_id}/steer")
async def steer_run(run_id: str, request: Request):
    if bad := _check_id(run_id):
        return bad
    text = (await _json_body(request)).get("text")
    if not isinstance(text, str) or not text.strip():
        return _error("text가 필요합니다", 400)
    return await _forward("POST", f"/v1/runs/{run_id}/steer", json={"input": text[:MAX_TEXT_CHARS]})


@app.post("/api/runs/{run_id}/approval")
async def approve_run(run_id: str, request: Request):
    if bad := _check_id(run_id):
        return bad
    body = await _json_body(request)
    choice = body.get("choice")
    if choice not in ("once", "session", "always", "deny"):
        return _error("잘못된 choice", 400)
    payload = {"choice": choice} | ({"request_id": body["request_id"]} if isinstance(body.get("request_id"), str) else {})
    return await _forward("POST", f"/v1/runs/{run_id}/approval", json=payload)


# --- scheduled jobs ------------------------------------------------------------------------------

def _job_fields(body: dict) -> dict:
    return {k: body[k].strip() if k != "prompt" else body[k]
            for k in ("name", "prompt", "schedule") if isinstance(body.get(k), str)}


@app.get("/api/jobs")
async def list_jobs():
    return await _forward("GET", "/api/jobs")


@app.post("/api/jobs")
async def create_job(request: Request):
    fields = _job_fields(await _json_body(request))
    if not all(fields.get(k) for k in ("name", "prompt", "schedule")):
        return _error("name, prompt, schedule이 모두 필요합니다", 400)
    return await _forward("POST", "/api/jobs", json=fields | {"deliver": JOB_DELIVER})


@app.patch("/api/jobs/{job_id}")
async def update_job(job_id: str, request: Request):
    if bad := _check_id(job_id):
        return bad
    fields = _job_fields(await _json_body(request))
    if not fields:
        return _error("name, prompt, schedule 중 하나가 필요합니다", 400)
    return await _forward("PATCH", f"/api/jobs/{job_id}", json=fields)


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str):
    if bad := _check_id(job_id):
        return bad
    return await _forward("DELETE", f"/api/jobs/{job_id}")


@app.post("/api/jobs/{job_id}/{action}")
async def job_action(job_id: str, action: str):
    if bad := _check_id(job_id):
        return bad
    if action not in ("pause", "resume", "run"):
        return _error("action은 pause, resume, run 중 하나입니다", 400)
    return await _forward("POST", f"/api/jobs/{job_id}/{action}", json={})


# --- chat stream ---------------------------------------------------------------------------------

def _valid_message(message: object) -> str | list | None:
    """A non-empty string, or Part[] with text and small data-URL images only (see API.md)."""
    if isinstance(message, str):
        return message[:MAX_TEXT_CHARS] if message.strip() else None
    if not isinstance(message, list) or not message:
        return None
    images = 0
    for part in message:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind == "text" and isinstance(part.get("text"), str):
            continue
        url = (part.get("image_url") or {}).get("url") if kind == "image_url" else None
        if not (isinstance(url, str) and IMAGE_DATA_URL_RE.match(url) and len(url) <= MAX_IMAGE_URL_CHARS):
            return None
        images += 1
    return message if images <= MAX_IMAGES else None


def _sse_error(message: str) -> bytes:
    return (f"event: error\ndata: {json.dumps({'message': message}, ensure_ascii=False)}\n\n"
            "event: done\ndata: {}\n\n").encode()


@app.post("/api/sessions/{session_id}/chat/stream")
async def chat_stream(session_id: str, request: Request):
    if bad := _check_id(session_id):
        return bad
    message = _valid_message((await _json_body(request)).get("message"))
    if message is None:
        return _error("message가 비어 있거나 첨부 형식이 잘못됐습니다 (API.md 참고)", 400)

    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    browser = {"connected": True}

    async def emit(chunk: bytes | None) -> None:
        if browser["connected"] or chunk is None:  # tab closed: keep draining upstream, drop the bytes
            await queue.put(chunk)

    async def pump() -> None:
        # Runs detached from the browser request: Hermes interrupts a turn when its SSE client
        # disconnects, so we keep reading upstream even after the tab closes (run finishes, gets stored).
        try:
            async with _upstream.stream("POST", f"/api/sessions/{session_id}/chat/stream",
                                        json={"message": message}, timeout=STREAM_TIMEOUT) as upstream:
                if upstream.status_code != 200:
                    await emit(_sse_error(f"Hermes 오류 (HTTP {upstream.status_code})"))
                    return
                async for chunk in upstream.aiter_bytes():
                    await emit(chunk)
        except httpx.HTTPError:
            await emit(_sse_error("Hermes에 연결할 수 없습니다"))
        finally:
            await emit(None)

    task = asyncio.create_task(pump())
    _background.add(task)
    task.add_done_callback(_background.discard)

    async def relay():
        try:
            while (chunk := await queue.get()) is not None:
                yield chunk
        finally:
            browser["connected"] = False

    return StreamingResponse(relay(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


app.include_router(tasks.router)
app.include_router(claude_chat.router)
app.include_router(works_web.router)
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
