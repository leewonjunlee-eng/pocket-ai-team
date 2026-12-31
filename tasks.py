"""Task panel API: agents registry and Kanban cards. Mounted by app.py, which enforces login and CSRF."""
import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import lanes
import outside

router = APIRouter()
_registry_lock = asyncio.Lock()
MAX_TITLE_CHARS = 200
MAX_BODY_CHARS = 30_000
LIST_LIMIT = 100
TASK_COLUMNS = "id, title, assignee, status, created_by, created_at, started_at, completed_at"


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": {"message": message}}, status_code=status)


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _text(body: dict, key: str, limit: int) -> str:
    value = body.get(key)
    return value.strip().replace("\0", "")[:limit] if isinstance(value, str) else ""


@router.get("/api/agents")
async def list_agents():
    try:
        agents = lanes.load_agents()
        return {"agents": [{"name": n, **a} for n, a in agents.items()], "kinds": lanes.KINDS,
                "spare_doc": next(iter(lanes.spare_docs(agents)), "")}
    except lanes.LaneError as exc:
        return _error(str(exc), 500)


@router.get("/api/agents/{name}/prompt")
async def agent_prompt(name: str):
    try:
        agent = lanes.load_agents().get(name)
        if not agent or agent["kind"] != lanes.EXTERNAL:
            return _error("외부 에이전트가 아닙니다", 404)
        return {"prompt": outside.connect_prompt(name, agent)}
    except lanes.LaneError as exc:
        return _error(str(exc), 500)


@router.put("/api/agents/{name}")
async def put_agent(name: str, request: Request):
    body = await _body(request)
    try:
        async with _registry_lock:
            agent = lanes.put_agent(name, body)
    except lanes.LaneError as exc:
        return _error(str(exc))
    return {"name": name, **agent}


@router.delete("/api/agents/{name}")
async def delete_agent(name: str):
    try:
        async with _registry_lock:
            agents = lanes.load_agents()
            if name not in agents:
                return _error("없는 에이전트입니다", 404)
            lanes.refuse_with_open_cards(name)
            lanes.save_agents({n: a for n, a in agents.items() if n != name})
    except lanes.LaneError as exc:
        return _error(str(exc))
    return {"ok": True}


@router.get("/api/tasks")
async def list_tasks():
    try:
        rows = await asyncio.to_thread(
            lanes.query, f"SELECT {TASK_COLUMNS} FROM tasks WHERE status != 'archived' "
                         "ORDER BY status IN ('done') , created_at DESC LIMIT ?", (LIST_LIMIT,))
    except lanes.LaneError as exc:
        return _error(str(exc), 502)
    return {"tasks": rows}


def _task_detail(task_id: str) -> dict | None:
    rows = lanes.query(f"SELECT {TASK_COLUMNS}, body, result FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return None
    comments = lanes.query("SELECT author, body, created_at FROM task_comments WHERE task_id = ? ORDER BY id", (task_id,))
    runs = lanes.query("SELECT profile, status, outcome, summary, error, started_at, ended_at FROM task_runs "
                       "WHERE task_id = ? ORDER BY id", (task_id,))
    work = lanes.WORK_DIR / task_id
    files = sorted(str(p.relative_to(work)) for p in work.rglob("*") if p.is_file())[:50] if work.is_dir() else []
    return {"task": rows[0], "comments": comments, "runs": runs, "files": files, "work_dir": str(work) if files else None}


@router.get("/api/tasks/{task_id}")
async def get_task(task_id: str):
    if not lanes.TASK_ID_RE.fullmatch(task_id):
        return _error("잘못된 id")
    try:
        detail = await asyncio.to_thread(_task_detail, task_id)
    except lanes.LaneError as exc:
        return _error(str(exc), 502)
    return detail or _error("없는 작업입니다", 404)


@router.post("/api/tasks")
async def create_task(request: Request):
    body = await _body(request)
    title, text, agent = (_text(body, k, n) for k, n in (("title", MAX_TITLE_CHARS), ("body", MAX_BODY_CHARS), ("agent", 40)))
    title = " ".join(title.split())
    try:
        if agent not in lanes.load_agents():
            return _error("등록된 에이전트를 고르세요")
        if not title:
            return _error("제목이 필요합니다")
        out = await asyncio.to_thread(lanes.kanban, "create", "--body-file", "-", "--assignee", agent,
                                      "--created-by", "web", "--json", "--", title, stdin=text)
        return JSONResponse({"id": json.loads(out)["id"]}, status_code=201)
    except lanes.LaneError as exc:
        return _error(str(exc), 502)


@router.post("/api/tasks/{task_id}/{action}")
async def task_action(task_id: str, action: str, request: Request):
    if not lanes.TASK_ID_RE.fullmatch(task_id):
        return _error("잘못된 id")
    note = _text(await _body(request), "text", MAX_BODY_CHARS)
    commands = {
        "retry": ("unblock", f"--reason=사용자: {note or '다시 시도'}", task_id),
        "stop": (task_id, "사용자가 중지했습니다"),
        "archive": ("archive", task_id),
    }
    if action not in commands:
        return _error("action은 retry, stop, archive 중 하나입니다")
    try:
        await asyncio.to_thread(lanes.block if action == "stop" else lanes.kanban, *commands[action])
    except lanes.LaneError as exc:
        return _error(str(exc), 409)
    return {"ok": True}
