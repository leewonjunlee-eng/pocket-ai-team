"""Shared by the web app (tasks.py) and the runner (runner.py): agent registry + Kanban access.

A "lane" is a Kanban assignee that is not a Hermes profile. Hermes leaves such cards in `ready`
("control-plane lanes that pull via claim_task"), and runner.py picks them up.
Reads open kanban.db read-only (the hermes CLI costs ~2.6 s of CPU per call); every write uses the CLI.
"""
import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

HOME = Path.home()
HERMES_HOME = Path(os.environ.get("HERMES_HOME", HOME / ".hermes"))
HERMES_BIN = os.environ.get("HERMES_BIN", str(HOME / ".local/bin/hermes"))
KANBAN_DB = Path(os.environ.get("KANBAN_DB", HERMES_HOME / "kanban.db"))
LANES_DIR = Path(os.environ.get("LANES_DIR", HOME / "agent-lanes"))
REGISTRY = LANES_DIR / "agents.json"
GOOGLE = LANES_DIR / "google.json"  # {"sheet": "<spreadsheet id>", "spare_docs": ["<unused shared document>"]}
WORK_DIR = LANES_DIR / "work"

# What the web may create. Arbitrary commands are deliberately not a kind: a web login must not equal a shell.
EXTERNAL = "external"  # runs elsewhere and works through its document (outside.py); the runner never executes it
KINDS = ("claude", "codex", "openrouter", EXTERNAL)
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/\[\]-]{0,99}$")  # becomes an argv value: never starts with "-"
DOC_RE = re.compile(r"(?:https://docs\.google\.com/document/(?:u/\d+/)?d/)?([A-Za-z0-9_-]{25,100})(?:[/?#].*)?")
TASK_ID_RE = re.compile(r"^t_[0-9a-f]{4,32}$")
RESERVED_NAMES = ("default", "hermes", "user", "web")
MAX_TIMEOUT_MINUTES = 120
DEFAULT_TIMEOUT_MINUTES = 30
CLI_TIMEOUT_SECONDS = 60


class LaneError(Exception):
    """Message is safe to show to the user."""


def load_agents() -> dict[str, dict]:
    try:
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise LaneError(f"{REGISTRY.name} 파일이 깨졌습니다: {exc}") from exc
    return data if isinstance(data, dict) else {}


def save_agents(agents: dict[str, dict]) -> None:
    _write_json(REGISTRY, agents)


def doc_id(link: str) -> str:
    """Document id from a Google Docs link (or the bare id)."""
    match = DOC_RE.fullmatch(link.strip())
    if not match:
        raise LaneError("구글 문서 링크가 아닙니다 (https://docs.google.com/document/d/... 형식)")
    return match[1]


def doc_url(doc: str) -> str:
    return f"https://docs.google.com/document/d/{doc}/edit"


def google() -> dict:
    try:
        data = json.loads(GOOGLE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise LaneError(f"{GOOGLE.name} 파일이 깨졌습니다") from exc
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    LANES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def spare_docs(agents: dict[str, dict]) -> list[str]:
    """Empty shared documents no agent has used. The service account cannot create documents itself (Google: 403)."""
    taken = {a.get("doc") for a in agents.values()}
    return [d for d in google().get("spare_docs", []) if d not in taken]


def refuse_with_open_cards(name: str) -> None:
    """Cards know their agent only by name: they must not fall to a different agent that takes the name."""
    if KANBAN_DB.exists() and query("SELECT id FROM tasks WHERE assignee = ? AND status NOT IN ('done', 'archived') LIMIT 1", (name,)):
        raise LaneError("끝나지 않은 작업이 있습니다. 작업을 끝내거나 보관한 뒤 다시 시도하세요")


def put_agent(name: str, body: dict) -> dict:
    """Validate and save. Every agent has its own document: nobody else's, and never one another agent has used."""
    agents, config = load_agents(), google()
    if body.get("new") is True and name in agents:
        raise LaneError("같은 이름의 에이전트가 이미 있습니다")
    taken = {a.get("doc") for n, a in agents.items() if n != name}
    spare = spare_docs({n: a for n, a in agents.items() if n != name})
    if body.get("kind") == EXTERNAL and not body.get("doc"):
        doc = agents.get(name, {}).get("doc") or next(iter(spare), "")
        if not doc:
            raise LaneError("남은 빈 문서가 없습니다. 새 구글 문서를 만들어 서비스 계정에 편집자로 공유하고 링크를 넣으세요")
        body = body | {"doc": doc}
    agent = valid_agent(name, body)
    if agent["doc"] and agent["doc"] in taken:
        raise LaneError("다른 에이전트가 쓰는 문서입니다. 에이전트마다 다른 문서를 넣으세요")
    if name in agents and agents[name]["kind"] != agent["kind"]:
        refuse_with_open_cards(name)
    save_agents(agents | {name: agent})
    if agent["doc"] in spare:  # for good, even if the agent is deleted: the next one must not read its history
        _write_json(GOOGLE, config | {"spare_docs": [d for d in spare if d != agent["doc"]]})
    return agent


def valid_agent(name: str, body: dict) -> dict:
    """Validated registry entry, or LaneError."""
    if not NAME_RE.fullmatch(name) or name in RESERVED_NAMES:
        raise LaneError("이름은 영어 소문자로 시작하는 2~31자(소문자, 숫자, -)여야 합니다")
    if (HERMES_HOME / "profiles" / name).exists():
        raise LaneError("같은 이름의 Hermes 프로필이 있습니다. 다른 이름을 쓰세요")
    kind, model = body.get("kind"), body.get("model") or ""
    if kind not in KINDS:
        raise LaneError(f"kind는 {', '.join(KINDS)} 중 하나입니다")
    if not isinstance(model, str) or (model and not MODEL_RE.fullmatch(model)):
        raise LaneError("모델 이름 형식이 잘못됐습니다")
    if kind == "openrouter" and not model:
        raise LaneError("openrouter는 모델 이름이 필요합니다 (예: nvidia/nemotron-3-ultra-550b-a55b:free)")
    minutes = body.get("timeout_minutes", DEFAULT_TIMEOUT_MINUTES)
    if type(minutes) is not int or not 1 <= minutes <= MAX_TIMEOUT_MINUTES:
        raise LaneError(f"제한 시간은 1~{MAX_TIMEOUT_MINUTES}분입니다")
    texts = {k: body.get(k) or "" for k in ("description", "instructions")}
    if not all(isinstance(v, str) for v in texts.values()):
        raise LaneError("설명과 지침은 글자여야 합니다")
    doc = body.get("doc") or ""
    if not isinstance(doc, str):
        raise LaneError("구글 문서 링크가 아닙니다")
    if kind == EXTERNAL and not doc.strip():
        raise LaneError("외부 에이전트는 구글 문서 링크가 필요합니다")
    return {"kind": kind, "model": model, "doc": doc_id(doc) if doc.strip() else "", "description": texts["description"].strip()[:300],
            "instructions": texts["instructions"].strip()[:8000],
            "timeout_minutes": minutes, "enabled": body.get("enabled") is not False,
            "wake": kind == EXTERNAL and body.get("wake") is True}  # Telegram the user when it has work: it cannot poll often


def query(sql: str, params: tuple = ()) -> list[dict]:
    if not KANBAN_DB.exists():
        return []
    try:
        with closing(sqlite3.connect(f"{KANBAN_DB.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params)]
    except sqlite3.Error as exc:
        raise LaneError(f"Kanban을 읽지 못했습니다: {exc}") from exc


def kanban(*args: str, stdin: str | None = None) -> str:
    """Run `hermes kanban --board default ...`; stdout, or LaneError with the CLI's own message."""
    try:
        done = subprocess.run([HERMES_BIN, "kanban", "--board", "default", *args], input=stdin or "",
                              capture_output=True, text=True, encoding="utf-8", timeout=CLI_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaneError(f"hermes 명령을 실행하지 못했습니다: {type(exc).__name__}") from exc
    if done.returncode:
        raise LaneError((done.stderr or done.stdout).strip()[-500:] or f"hermes kanban 실패 ({done.returncode})")
    return done.stdout


def block(task_id: str, reason: str) -> None:
    """Block for the user. Two blocks of the same kind in a row look like an unblock loop to Hermes, which then
    moves the card to `triage` and may auto-decompose it. Only people retry lane cards, so alternate the kind."""
    rows = query("SELECT block_kind FROM tasks WHERE id = ?", (task_id,))
    kind = "capability" if rows and rows[0]["block_kind"] == "needs_input" else "needs_input"
    kanban("block", f"--kind={kind}", task_id, reason)
