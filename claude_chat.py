"""Claude Code chat: a message typed on the web goes straight to Claude Code on this server, not through Hermes.
Mounted by app.py, which enforces login and CSRF.

The approval callback is the only security boundary. CLAUDE_ROOT is where Claude starts, not a wall:
an approved command can do anything the server's account can. Whatever Claude Code would ask about in a
terminal is asked on the web, and no answer means no. The user may relax this per chat (MODES); "full" asks nothing.

A run lives here, not in the browser request: a phone may drop the stream, come back and replay it from the start.
"""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import claude_agent_sdk as sdk
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

import claude_photos as photos
import runner

router = APIRouter()
log = logging.getLogger("uvicorn.error")

ROOT = Path(os.environ.get("CLAUDE_ROOT", Path.home() / "projects")).resolve()
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", str(Path.home() / ".local/bin/claude"))
MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-6")
MODELS = {"claude-opus-5-6": "Opus 5.6", "claude-fable-5-2": "Fable 5.2", "claude-opus-5-5": "Opus 5.5",
          "claude-sonnet-5-5": "Sonnet 5.5", "claude-haiku-5-5": "Haiku 5.5"}
MODELS.setdefault(MODEL, MODEL)
MODES = ("ask", "edits", "full")  # ask every time / plain file edits are free / nothing is asked
KEEP_ENV = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "SHELL", "TMPDIR")
MAX_TEXT_CHARS = 60_000
MAX_RUNS = 3  # each is a Node process of a few hundred MB
MAX_PREVIEW_CHARS = 6_000
APPROVAL_SECONDS = 30 * 60
ALERT_AFTER_SECONDS = 20  # someone looking at the page answers sooner than this
WEB_URL = os.environ.get("WEB_URL", "http://127.0.0.1:8080").rstrip("/")
STOP_SECONDS = 10
KEEPALIVE_SECONDS = 15
MAX_QUEUED = 20
KEEP_FINISHED_SECONDS = 10 * 60
LIST_LIMIT = 50
ID_RE = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MEDIA_RE = re.compile(r"media\s*:", re.I)  # `hermes send` would attach the file named after "MEDIA:"
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")
# These wait for a person at a terminal, or outlive the turn.
NO_TOOLS = ["AskUserQuestion", "EnterPlanMode", "ExitPlanMode", "EnterWorktree", "CronCreate", "ScheduleWakeup"]
FULL_WARNING = "이 대화에서는 앞으로 묻지 않습니다. sudo와 삭제를 포함해 서버의 모든 명령이 바로 실행됩니다."
INTERRUPTED = "[Request interrupted by user"  # Claude Code writes this into the session as if the user said it
PROMPT = (f"The user is chatting from a web page, often on a phone. The working folder {ROOT} holds one project per "
          "subfolder; ask which one if it is unclear. Before working in a project, read its CLAUDE.md (or AGENTS.md) "
          "and follow it. Commands and edits the user must approve are shown to them as buttons. "
          "[첨부 사진: path] in a message is a photo the user attached: open it with Read before answering. "
          "If you need a decision, ask in plain text and end your turn. "
          "Nothing keeps running after your turn ends, so never promise to report back later.")


@dataclass
class Run:
    id: str
    session: str
    message: str
    model: str
    base: int  # messages already in the session, so a reopened chat does not show this turn twice
    frames: list[tuple[str, dict]] = field(default_factory=list)
    pending: dict[str, asyncio.Future] = field(default_factory=dict)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    client: sdk.ClaudeSDKClient | None = None
    task: asyncio.Task | None = None
    queue: list[dict] = field(default_factory=list)  # {id, text, photos}: sent while Claude works, answered in order afterwards
    closing: bool = False  # takes no more messages
    stopping: bool = False
    alerted: bool = False  # Telegram already knows that this run is waiting
    ended: float = 0

    def emit(self, event: str, **data) -> None:
        self.frames.append((event, {"run_id": self.id, **data}))
        self.wake.set()
        self.wake = asyncio.Event()


_runs: dict[str, Run] = {}
_modes: dict[str, str] = {}  # session -> MODES, "ask" if missing; forgotten on restart


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": {"message": message}}, status_code=status)


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _active() -> list[Run]:
    now = time.time()
    for run in [r for r in _runs.values() if r.ended and now - r.ended > KEEP_FINISHED_SECONDS]:
        del _runs[run.id]
    return [r for r in _runs.values() if not r.ended]


# --- approval --------------------------------------------------------------------------------------

def plain_edit(tool: str, args: dict) -> bool:
    """An edit that the "edits" mode may cover: inside ROOT and not a dot-file or dot-folder (.git, .claude,
    .env), because hooks and settings there can run commands."""
    target = args.get("file_path") or args.get("notebook_path")
    if tool not in EDIT_TOOLS or not isinstance(target, str) or not target:
        return False
    path = (ROOT / target).resolve()
    return path.is_relative_to(ROOT) and not any(p.startswith(".") for p in path.relative_to(ROOT).parts)


def preview(tool: str, args: dict) -> str:
    if tool == "Bash":
        return str(args.get("command", ""))  # never cut: the user must see all of what they approve
    if tool in EDIT_TOOLS:
        lines = [str(args.get("file_path") or args.get("notebook_path") or "")]
        lines += ["- " + line for line in str(args.get("old_string", "")).splitlines()]
        new = args.get("new_string") or args.get("content") or args.get("new_source") or ""
        text = "\n".join(lines + ["+ " + line for line in str(new).splitlines()])
    else:
        text = json.dumps(args, ensure_ascii=False, indent=1)
    return text if len(text) <= MAX_PREVIEW_CHARS else text[:MAX_PREVIEW_CHARS] + f"\n… (전체 {len(text)}자 중 일부)"


def set_mode(session: str, mode: str) -> None:
    _modes[session] = mode
    if mode == "full":  # it covers what is already waiting, too
        for run in _active():
            if run.session == session:
                for waiting in [w for w in run.pending.values() if not w.done()]:
                    waiting.set_result("once")


async def alert(run: Run, tool: str, args: dict) -> None:
    """Telegram the user if nobody has answered. The command itself stays on the web page: it may hold secrets."""
    await asyncio.sleep(ALERT_AFTER_SECONDS)
    if run.alerted or not runner.NOTIFY.startswith("telegram:"):
        return
    run.alerted = True
    about = args.get("description") or (Path(args["file_path"]).name if isinstance(args.get("file_path"), str) else "")
    text = f"🔐 Claude Code 승인 대기: {tool}{f' · {str(about)[:200]}' if about else ''}\n작업: {' '.join(photos.title(run.message).split())[:100]}"
    text = MEDIA_RE.sub("media ", text)
    await asyncio.to_thread(runner.telegram, {"id": run.id}, f"{text}\n\n{APPROVAL_SECONDS // 60}분 안에 답이 없으면 거부됩니다.\n"
                                                             f"{WEB_URL}/#claude={run.session}")


async def approve(run: Run, tool: str, args: dict, context: sdk.ToolPermissionContext):
    if run.stopping:
        return sdk.PermissionResultDeny(message="Stopped by the user.", interrupt=True)
    mode, editable = _modes.get(run.session, "ask"), plain_edit(tool, args)
    if mode == "full" or (mode == "edits" and editable) or photos.readable(tool, args):
        return sdk.PermissionResultAllow()
    request_id, answer = uuid.uuid4().hex, asyncio.get_running_loop().create_future()
    run.pending[request_id] = answer
    choices = [{"value": "once", "label": "허용"},
               *([{"value": "edits", "label": "부분 허용 (파일 수정)"}] if editable else []),
               {"value": "full", "label": "전체 허용", "confirm": FULL_WARNING},
               {"value": "deny", "label": "거부"}]
    run.emit("approval.request", request_id=request_id, choices=choices, command=preview(tool, args),
             description=" · ".join(filter(None, [tool, args.get("description"), context.decision_reason])))
    alarm = asyncio.create_task(alert(run, tool, args))
    try:
        choice = await asyncio.wait_for(answer, APPROVAL_SECONDS)
    except asyncio.TimeoutError:
        run.emit("assistant.commentary", text="30분 동안 답이 없어 거부했습니다.")
        return sdk.PermissionResultDeny(message="No answer from the user in time. Do not retry; explain what you need.")
    finally:
        alarm.cancel()
        run.pending.pop(request_id, None)
        run.alerted = run.alerted and bool(run.pending)
    if choice == "edits" and not editable:  # was not offered: it must not let a command through
        choice = "deny"
    if choice in ("edits", "full"):
        set_mode(run.session, choice)
    if choice != "deny":
        return sdk.PermissionResultAllow()
    return sdk.PermissionResultDeny(message="The user denied this.", interrupt=run.stopping)


# --- one turn --------------------------------------------------------------------------------------

def options(run: Run, resume: bool) -> sdk.ClaudeAgentOptions:
    return sdk.ClaudeAgentOptions(
        cwd=str(ROOT), cli_path=CLAUDE_BIN, model=run.model, permission_mode="default",
        can_use_tool=lambda tool, args, context: approve(run, tool, args, context),
        # Not "project": a .claude/settings.json inside a project could allow commands or run hooks without asking.
        setting_sources=["user"], strict_mcp_config=True, disallowed_tools=NO_TOOLS,
        system_prompt={"type": "preset", "preset": "claude_code", "append": PROMPT},
        include_partial_messages=True,
        max_buffer_size=200_000_000,  # one JSON line holds a whole photo that Claude has read; the default is 1 MB
        # The SDK passes our whole environment on (web password, session secret) and can only override it.
        # Background commands would be killed when the turn ends, after Claude promised to report back.
        env={k: "" for k in os.environ if k not in KEEP_ENV} | {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"},
        **({"resume": run.session} if resume else {"session_id": run.session}))


def relay(run: Run, message: object, tools: dict[str, str]) -> None:
    """Translate one SDK message into the events stream.js already draws for Hermes."""
    if getattr(message, "parent_tool_use_id", None):
        return  # inside a subagent; its tool call is shown, and its approvals still are
    if isinstance(message, sdk.StreamEvent):
        event = message.event
        delta = event.get("delta") or {}
        if event.get("type") == "content_block_start" and (event.get("content_block") or {}).get("type") == "text":
            run.emit("message.started")
        elif delta.get("type") == "text_delta":
            run.emit("assistant.delta", delta=delta["text"])
        elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
            run.emit("tool.progress", tool_name="_thinking", delta=delta["thinking"])
    elif isinstance(message, (sdk.AssistantMessage, sdk.UserMessage)) and isinstance(message.content, list):
        for block in message.content:
            if isinstance(block, sdk.ToolUseBlock):
                tools[block.id] = block.name
                run.emit("tool.started", tool_call_id=block.id, tool_name=block.name, preview=summary(block.input))
            elif isinstance(block, sdk.ToolResultBlock) and block.tool_use_id in tools:
                run.emit("tool.failed" if block.is_error else "tool.completed", tool_call_id=block.tool_use_id,
                         tool_name=tools.pop(block.tool_use_id))


def summary(args: dict) -> str:
    for key in ("description", "command", "file_path", "pattern", "query", "url", "prompt"):
        if isinstance(args.get(key), str) and args[key]:
            return args[key][:200]
    return ""


async def work(run: Run, resume: bool) -> None:
    tools: dict[str, str] = {}
    try:
        async with sdk.ClaudeSDKClient(options(run, resume)) as client:
            run.client = client
            text, first, failed = run.message, True, False
            while not run.stopping:  # it may have been stopped while Claude was starting
                await client.query(text)
                async for message in client.receive_response():
                    if first and isinstance(message, sdk.SystemMessage) and message.subtype == "init":
                        first = False
                        run.emit("run.started", runtime={"model": f"Claude Code · {message.data.get('model', '')}"})
                    relay(run, message, tools)
                    if isinstance(message, sdk.ResultMessage) and message.is_error and not run.stopping:
                        failed = True  # a usage limit, for one: the waiting messages would only fail too
                        run.emit("run.failed", error=str(message.result or message.subtype)[:2000])
                if failed or run.stopping or not run.queue:
                    run.closing = True
                    break
                item = run.queue.pop(0)
                text = photos.join(item["text"], item["photos"])
                run.emit("user.message", text=item["text"], photos=item["photos"])
                run.emit("queue", items=list(run.queue))
        if not failed:
            run.emit("run.cancelled" if run.stopping else "run.completed")
    except asyncio.CancelledError:
        run.emit("run.cancelled")
        raise
    except Exception:  # whatever broke, the page must learn that the run is over
        log.exception("claude run %s failed", run.id)
        run.emit("run.cancelled" if run.stopping else "run.failed", error="Claude Code 실행에 실패했습니다. 서버 로그를 확인하세요.")
    finally:
        run.client, run.ended, run.closing = None, time.time(), True
        run.emit("done")


async def _reap(run: Run) -> None:
    await asyncio.sleep(STOP_SECONDS)
    if not run.ended:
        run.task.cancel()


# --- routes ----------------------------------------------------------------------------------------

def _history(session: str) -> tuple[list[dict], str]:
    """Session file -> the message shape messages.js draws, and the model that answered last."""
    out: list[dict] = []
    model = MODEL
    for item in sdk.get_session_messages(session, directory=str(ROOT)):
        content = item.message.get("content") if isinstance(item.message, dict) else None
        if isinstance(item.message, dict) and item.message.get("model") in MODELS:
            model = item.message["model"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for block in blocks:
            if block.get("type") == "text" and block["text"].strip() and not block["text"].startswith(INTERRUPTED):
                out.append({"role": item.type,
                            "content": photos.content(block["text"]) if item.type == "user" else block["text"]})
            elif block.get("type") == "tool_use":
                out.append({"role": "tool", "tool_name": block["name"], "content": preview(block["name"], block["input"])})
    return out, model


@router.get("/api/claude/models")
async def models():
    return {"default": MODEL, "models": [{"id": id, "name": name} for id, name in MODELS.items()]}


@router.get("/api/claude/sessions")
async def sessions():
    found = await asyncio.to_thread(sdk.list_sessions, directory=str(ROOT), limit=LIST_LIMIT, include_worktrees=False)
    active = {r.session: r for r in _active()}
    listed = [{"id": s.session_id, "title": photos.title(s.custom_title or s.first_prompt or s.summary), "updated": s.last_modified,
               "running": s.session_id in active} for s in found]
    fresh = [{"id": r.session, "title": photos.title(r.message), "updated": time.time() * 1000, "running": True}
             for r in active.values() if r.session not in {s["id"] for s in listed}]
    return {"root": str(ROOT), "sessions": fresh + listed}


@router.get("/api/claude/sessions/{session}/messages")
async def messages(session: str):
    if not ID_RE.fullmatch(session):
        return _error("잘못된 id")
    run = next((r for r in _active() if r.session == session), None)
    history, model = await asyncio.to_thread(_history, session)
    mode = _modes.get(session, "ask")
    if run:
        return {"messages": history[:run.base], "mode": mode, "model": run.model,
                "run": {"id": run.id, "message": photos.content(run.message)}}
    return {"messages": history, "mode": mode, "model": model, "run": None}


@router.post("/api/claude/sessions/{session}/mode")
async def change_mode(session: str, request: Request):
    mode = (await _body(request)).get("mode")
    if not ID_RE.fullmatch(session) or mode not in MODES:
        return _error(f"mode는 {', '.join(MODES)} 중 하나입니다")
    set_mode(session, mode)
    return {"ok": True}


@router.post("/api/claude/photos")
async def add_photo(request: Request):
    data = bytearray()
    async for chunk in request.stream():  # no length header is sent with chunked uploads
        data += chunk
        if len(data) > photos.MAX_BYTES:
            return _error("사진 한 장이 100MB를 넘습니다", 413)
    try:
        return JSONResponse({"name": await asyncio.to_thread(photos.save, bytes(data))}, status_code=201)
    except photos.PhotoError as exc:
        return _error(str(exc))


@router.get("/api/claude/photos/{name}")
async def show_photo(name: str):
    data = await asyncio.to_thread(photos.preview, name)
    return Response(data, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000, immutable"}) \
        if data else _error("없는 사진입니다", 404)


def _message(body: dict) -> tuple[str, list[str]] | JSONResponse:
    text, names = body.get("message", ""), body.get("photos", [])
    if not photos.known(names):
        return _error("사진을 찾지 못했습니다. 다시 첨부해 주세요")
    if not isinstance(text, str) or not (text.strip() or names):
        return _error("message가 비어 있습니다")
    return text.strip()[:MAX_TEXT_CHARS], names


@router.post("/api/claude/runs")
async def start(request: Request):
    body = await _body(request)
    message, session, mode = _message(body), body.get("session_id"), body.get("mode", "ask")
    if isinstance(message, Response):
        return message
    if session is not None and not (isinstance(session, str) and ID_RE.fullmatch(session)):
        return _error("잘못된 id")
    if mode not in MODES:
        return _error(f"mode는 {', '.join(MODES)} 중 하나입니다")
    model = body.get("model")
    if model is not None and not (isinstance(model, str) and model in MODELS):
        return _error("지원하지 않는 Claude 모델입니다. 모델을 다시 선택하세요")
    base, last = 0, MODEL
    if session:
        if not await asyncio.to_thread(sdk.get_session_info, session, directory=str(ROOT)):
            return _error("대화를 찾지 못했습니다. 새 대화를 시작하세요", 404)
        history, last = await asyncio.to_thread(_history, session)
        base = len(history)
    # No await from here to the registration, so two requests cannot both pass the checks.
    active = _active()
    if any(r.session == session for r in active):
        return _error("이 대화는 아직 작업 중입니다", 409)
    if len(active) >= MAX_RUNS:
        return _error(f"동시에 {MAX_RUNS}개까지만 실행할 수 있습니다", 429)
    run = Run(id=str(uuid.uuid4()), session=session or str(uuid.uuid4()), message=photos.join(*message),
              model=model or last, base=base)
    _runs[run.id] = run
    if not session:  # an existing chat keeps the mode chosen in it
        _modes[run.session] = mode
    run.task = asyncio.create_task(work(run, resume=bool(session)))
    return JSONResponse({"id": run.id, "session_id": run.session}, status_code=201)


async def follow(run: Run) -> AsyncIterator[bytes]:
    sent = 0
    while True:
        wake, ended = run.wake, run.ended
        while sent < len(run.frames):
            event, data = run.frames[sent]
            sent += 1
            if event == "approval.request" and data["request_id"] not in run.pending:
                continue  # replay: already answered
            yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
        if ended and sent == len(run.frames):
            return
        try:
            await asyncio.wait_for(wake.wait(), KEEPALIVE_SECONDS)
        except asyncio.TimeoutError:
            yield b": keepalive\n\n"


@router.get("/api/claude/runs/{run_id}/stream")
async def stream(run_id: str):
    run = _runs.get(run_id)
    if not run:
        return _error("없는 실행입니다", 404)
    return StreamingResponse(follow(run), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/api/claude/runs/{run_id}/approval")
async def answer(run_id: str, request: Request):
    body = await _body(request)
    run, request_id, choice = _runs.get(run_id), body.get("request_id"), body.get("choice")
    if choice not in ("once", "edits", "full", "deny"):
        return _error("choice는 once, edits, full, deny 중 하나입니다")
    waiting = run.pending.get(request_id) if run and isinstance(request_id, str) else None
    if not waiting or waiting.done():
        return _error("이미 처리됐거나 만료된 요청입니다", 409)
    waiting.set_result(choice)
    return {"ok": True}


@router.post("/api/claude/runs/{run_id}/queue")
async def enqueue(run_id: str, request: Request):
    message = _message(await _body(request))
    if isinstance(message, Response):
        return message
    run = _runs.get(run_id)
    if not run or run.closing or run.stopping:
        return _error("작업이 방금 끝났습니다", 409)  # the page sends it as a new turn
    if len(run.queue) >= MAX_QUEUED:
        return _error(f"{MAX_QUEUED}개까지 보내 둘 수 있습니다", 429)
    run.queue.append({"id": uuid.uuid4().hex, "text": message[0], "photos": message[1]})
    run.emit("queue", items=list(run.queue))
    return JSONResponse({"ok": True}, status_code=201)


@router.post("/api/claude/runs/{run_id}/queue/{item}/cancel")
async def unqueue(run_id: str, item: str):
    run = _runs.get(run_id)
    kept = [q for q in run.queue if q["id"] != item] if run else []
    if not run or len(kept) == len(run.queue):
        return _error("이미 시작했거나 없는 메시지입니다", 409)
    run.queue = kept
    run.emit("queue", items=list(kept))
    return {"ok": True}


@router.post("/api/claude/runs/{run_id}/stop")
async def stop(run_id: str):
    run = _runs.get(run_id)
    if not run:
        return _error("없는 실행입니다", 404)
    if run.ended or run.stopping:
        return {"ok": True}
    run.stopping = True
    for waiting in list(run.pending.values()):
        if not waiting.done():
            waiting.set_result("deny")
    reaper = asyncio.create_task(_reap(run))
    run.task.add_done_callback(lambda _: reaper.cancel())
    if run.client:
        try:
            await run.client.interrupt()
        except Exception:  # not connected yet, or already gone: the reaper ends it
            log.info("claude run %s: interrupt failed, will be cancelled", run.id)
    return {"ok": True}
