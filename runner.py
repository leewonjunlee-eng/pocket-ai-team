"""Lane runner: claims ready Kanban cards assigned to a registered agent, runs it, records the result.

Run:  python runner.py      (systemd user service: agent-runner; registry: ~/agent-lanes/agents.json)
One card per agent at a time, at most MAX_PARALLEL together (1-CPU server). Agents never get a permission bypass or the server's secrets.
"""
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import gdocs
import lanes
import outside
import photo_edit
import tidy
import works

log = logging.getLogger("runner")
POLL_SECONDS = 5
SHEET_SECONDS = 30
TIDY_SECONDS = 600
MAX_PARALLEL = 2
HISTORY_FILE = "지난기록.md"
CLAIM_MARGIN_SECONDS = 600  # the claim must outlive the run, or the dispatcher re-queues the card
MAX_RESULT_CHARS = 30_000  # Linux caps one argv string at 128 KiB; Korean is 3 bytes per char
SUMMARY_CHARS = 400
RECORD_ATTEMPTS = 5
RECORD_RETRY_SECONDS = 10
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", str(lanes.HOME / ".local/bin/claude"))
CODEX_BIN = os.environ.get("CODEX_BIN", str(lanes.HOME / ".npm-global/bin/codex"))
NOTIFY = os.environ.get("JOB_DELIVER", "")  # telegram:<chat_id>; only for cards created on the web
CLAUDE_TOOLS = "Read,Write,Edit,Glob,Grep,WebSearch,WebFetch"  # no Bash: it could read anything on the server
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
CHILD_PATH = f"{lanes.HERMES_HOME}/node/bin:{lanes.HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"
LIMIT_RE = re.compile(r"usage limit|limit reached|rate.?limit|quota|\b429\b|hit your .*limit", re.I)
AUTH_RE = re.compile(r"\b401\b|not logged in|log ?in again|/login|invalid api key|authentication|unauthorized", re.I)


@dataclass(frozen=True)
class Outcome:
    ok: bool
    text: str
    lost: bool = False  # someone else ended the run (Stop button, reclaim): nothing left to record


def child_env() -> dict[str, str]:
    return {"HOME": str(lanes.HOME), "PATH": CHILD_PATH, "LANG": "C.UTF-8"}


def isolate(work: Path, out: Path) -> list[str]:
    """Codex runs shell commands that could read the whole disk. Show it an empty home and /tmp holding only its login,
    itself and this card's folder: no other agent's work, Google key, Hermes data or processes.
    Claude needs no wrapper: --restricted keeps its file tools in the work dir (verified)."""
    home, node = str(lanes.HOME), f"{lanes.HERMES_HOME}/node"
    shown = [*("--ro-bind-try", node, node), *("--ro-bind-try", f"{home}/.npm-global", f"{home}/.npm-global"),
             *("--bind-try", f"{home}/.codex/auth.json", f"{home}/.codex/auth.json"),
             *("--ro-bind-try", f"{home}/.codex/config.toml", f"{home}/.codex/config.toml"),
             *("--bind", str(work), str(work)), *("--bind", str(out), str(out))]
    return ["bwrap", "--dev-bind", "/", "/", "--unshare-pid", "--proc", "/proc", "--die-with-parent",
            "--tmpfs", home, "--tmpfs", "/tmp", *shown, "--chdir", str(work)]


def tool_servers(agent: dict, work: Path) -> dict[str, dict]:
    """Extra tools, no shell: photo edits for a 척척 writer."""
    servers = {}
    if agent.get("photos"):
        servers["photos"] = {"command": sys.executable, "args": [str(Path(photo_edit.__file__).resolve()), "mcp", str(work)]}
    return servers


# Claude must ignore settings in the work dir: a planted .claude/settings.json hook is a shell (verified).
def command(agent: dict, out: Path, work: Path) -> list[str]:
    model = agent["model"]
    if agent["kind"] == "openrouter":
        return [sys.executable, str(Path(__file__).resolve()), "openrouter", model]
    if agent["kind"] == "claude":
        servers = tool_servers(agent, work)
        return [CLAUDE_BIN, "-p", "--output-format", "json", "--permission-mode", "acceptEdits",
                "--tools", CLAUDE_TOOLS, "--allowedTools", ",".join(["WebSearch", "WebFetch", *(f"mcp__{s}" for s in servers)]),
                "--restricted", "--setting-sources", "", "--strict-mcp-config", *(["--mcp-config", json.dumps({"mcpServers": servers})] if servers else []),
                *(["--model", model] if model else [])]
    return [*isolate(work, out), CODEX_BIN, "exec", "--skip-git-repo-check", "-s", "workspace-write", "-o", str(out),
            *(["-m", model] if model else []), "-"]


def failure_reason(text: str) -> str:
    text = text.strip()[-1500:]
    if LIMIT_RE.search(text):
        return f"한도 대기: {text}"
    if AUTH_RE.search(text):
        return f"로그인 필요: {text}"
    return f"실행 실패: {text or '출력 없음'}"


def owns_run(task_id: str, run_id: int) -> bool:
    try:
        rows = lanes.query("SELECT status, current_run_id FROM tasks WHERE id = ?", (task_id,))
    except lanes.LaneError as exc:  # a busy DB must not kill a healthy run
        log.warning("%s", exc)
        return True
    return bool(rows) and rows[0]["status"] == "running" and rows[0]["current_run_id"] == run_id


def _kill(proc: subprocess.Popen) -> None:
    """End the whole process group, including children that outlive the leader or ignore SIGTERM."""
    try:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                pass
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def run_cli(agent: dict, prompt: str, task_id: str, work: Path, still_owned) -> Outcome:
    logs = lanes.LANES_DIR / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stdin, stdout, stderr, out = (logs / f"{task_id}.{ext}" for ext in ("in", "out", "err", "last"))
    stdin.write_text(prompt, encoding="utf-8")
    out.write_text("")  # must exist to be shown inside the sandbox
    deadline = time.monotonic() + agent["timeout_minutes"] * 60
    with stdin.open("rb") as i, stdout.open("wb") as o, stderr.open("wb") as e:
        proc = subprocess.Popen(command(agent, out, work), stdin=i, stdout=o, stderr=e, cwd=work, env=child_env(),
                                start_new_session=True)
        try:
            while proc.poll() is None:
                if time.monotonic() > deadline:
                    return Outcome(False, f"시간 초과: {agent['timeout_minutes']}분 안에 끝나지 않았습니다")
                if not still_owned():
                    return Outcome(False, "중지됨", lost=True)
                time.sleep(2)
        finally:
            _kill(proc)
    raw, err = (p.read_text(encoding="utf-8", errors="replace") for p in (stdout, stderr))
    if agent["kind"] == "claude":
        return claude_outcome(raw, err)
    if agent["kind"] == "codex":
        raw = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    text = raw.strip()
    return Outcome(True, text) if proc.returncode == 0 and text else Outcome(False, failure_reason(err or text))


def claude_outcome(raw: str, err: str) -> Outcome:
    try:
        data = json.loads(raw)
    except ValueError:
        return Outcome(False, failure_reason(err or raw))
    text = str(data.get("result") or "") if isinstance(data, dict) else ""
    if not text or data.get("is_error") or data.get("subtype") != "success":
        return Outcome(False, failure_reason(text or err or raw))
    return Outcome(True, text)


def _env_value(name: str) -> str:
    """One key from Hermes' .env, read at call time so the runner never holds the rest."""
    for line in (lanes.HERMES_HOME / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip().strip("'\"")
    return ""


def openrouter_main(model: str) -> None:
    """Child process (`runner.py openrouter <model>`): prompt on stdin, answer on stdout."""
    request = urllib.request.Request(
        OPENROUTER_URL, method="POST",
        data=json.dumps({"model": model, "messages": [{"role": "user", "content": sys.stdin.read()}]}).encode(),
        headers={"Authorization": f"Bearer {_env_value('OPENROUTER_API_KEY')}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=lanes.MAX_TIMEOUT_MINUTES * 60) as response:
            sys.stdout.write(json.load(response)["choices"][0]["message"]["content"] or "")
    except urllib.error.HTTPError as exc:
        sys.exit(f"HTTP {exc.code} {exc.read(500).decode(errors='replace')}")
    except (OSError, ValueError, LookupError, TypeError) as exc:
        sys.exit(f"{type(exc).__name__}: {exc}")


def build_prompt(name: str, agent: dict, context: str, past: list[str] = ()) -> str:
    return "\n\n".join(filter(None, (
        f"너는 '{name}' 에이전트다. 아래 작업 카드 하나를 끝까지 처리하고, 마지막 답변에 결과를 한국어로 정리해라.",
        "규칙: 파일은 현재 작업 폴더 안에만 만든다. 결제, 외부 발송, 게시는 하지 말고 초안까지만 만든다. "
        "카드에 적힌 workspace 경로는 무시한다. "
        "사용자의 결정이 필요하면 추측하지 말고 무엇이 필요한지 써라.",
        agent.get("instructions") and f"# 이 에이전트의 지침\n{agent['instructions']}",
        agent.get("doc") and "마지막 답변은 네 구글 문서 끝에 자동으로 추가된다. 문서에 그대로 남길 완성된 내용으로 써라.",
        past and f"# 지난 작업 (최근 제목만)\n" + "\n".join(f"- {title}" for title in past) +
        f"\n내용은 작업 폴더의 '{HISTORY_FILE}'에 있다. 카드가 지난 작업을 이어 가라고 할 때만 그 제목을 검색해 필요한 부분만 읽어라.",
        f"# 작업 카드\n{context}")))


def usable_agents() -> dict[str, dict]:
    """Registry entries that still validate (hand edits, or a Hermes profile that took the name)."""
    usable = {}
    for name, agent in lanes.load_agents().items():
        try:
            usable[name] = lanes.valid_agent(name, agent)
        except (lanes.LaneError, AttributeError) as exc:
            log.warning("agent %s ignored: %s", name, exc)
    return usable


def next_card(agents: dict[str, dict]) -> dict | None:
    names = [n for n, a in agents.items() if a["enabled"] and a["kind"] != lanes.EXTERNAL]
    if not names:
        return None
    marks = ",".join("?" * len(names))
    rows = lanes.query(f"SELECT id, title, assignee, created_by FROM tasks WHERE status = 'ready' "
                       f"AND assignee IN ({marks}) ORDER BY priority DESC, created_at LIMIT 1", tuple(names))
    return rows[0] if rows else None


def record(task_id: str, run_id: int, outcome: Outcome) -> bool:
    """Write the result to the card. False if someone else ended the run first."""
    text = outcome.text.replace("\0", "")[:MAX_RESULT_CHARS]
    for attempt in range(RECORD_ATTEMPTS):
        if not owns_run(task_id, run_id):
            # After a timeout our own earlier write may have landed. A card the user stopped meanwhile is blocked, not done.
            rows = lanes.query("SELECT status FROM tasks WHERE id = ?", (task_id,)) if attempt else []
            return bool(rows) and rows[0]["status"] == ("done" if outcome.ok else "blocked")
        try:
            if outcome.ok:
                lanes.kanban("complete", f"--summary={text[:SUMMARY_CHARS]}", f"--result={text}", task_id)
            else:
                lanes.block(task_id, text)  # reasons always start with a Korean label, never "-"
            return True
        except lanes.LaneError as exc:
            log.warning("%s: result not recorded (try %d): %s", task_id, attempt + 1, exc)
            time.sleep(RECORD_RETRY_SECONDS)
    raise lanes.LaneError(f"{task_id}: 결과를 기록하지 못했습니다. 원본은 logs 폴더에 있습니다")


def notify(card: dict, outcome: Outcome) -> None:
    if not NOTIFY.startswith("telegram:") or card["created_by"] not in ("web", "sheet"):
        return
    telegram(card, f"{'✅' if outcome.ok else '⚠️'} {card['assignee']} · {card['title']}\n\n{outcome.text[:700]}")


def telegram(card: dict, text: str) -> None:
    try:
        subprocess.run([lanes.HERMES_BIN, "send", "-q", "-t", NOTIFY, "-f", "-"], input=text.replace("\0", ""), text=True,
                       encoding="utf-8", timeout=lanes.CLI_TIMEOUT_SECONDS, check=True, capture_output=True)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("notify failed for %s: %s", card["id"], type(exc).__name__)


def save_history(name: str, agent: dict, work: Path) -> list[str]:
    """Put past results in the card's folder, to be opened only if needed. Returns the latest titles for the prompt."""
    if not agent["doc"]:
        return []
    try:
        past = tidy.history(name, agent)
    except lanes.LaneError as exc:  # reference material only: the card can still be worked on
        log.warning("document not read: %s", exc)
        return []
    (work / HISTORY_FILE).unlink(missing_ok=True)  # an agent may have left a link here: never write through it
    (work / HISTORY_FILE).write_text(past, encoding="utf-8")
    return re.findall(r"^(?:## )?(\d{4}-\d\d-\d\d \d\d:\d\d · .*)$", past, re.M)[-10:]


def write_document(card: dict, agent: dict, outcome: Outcome) -> None:
    try:
        gdocs.append_doc(agent["doc"], card["title"], outcome.text)
    except lanes.LaneError as exc:  # the result is already safe on the card
        log.warning("%s: document not updated: %s", card["id"], exc)
        lanes.kanban("comment", "--author", "runner", card["id"], f"구글 문서에 쓰지 못했습니다. {exc}")


_last_tidy = 0.0


def tidy_documents(agents: dict[str, dict]) -> None:
    global _last_tidy
    if time.monotonic() - _last_tidy < TIDY_SECONDS and _last_tidy:
        return
    _last_tidy = time.monotonic()
    for name, agent in agents.items():
        if agent["doc"]:
            try:
                if old := tidy.tidy(name, agent):
                    log.info("%s: %d finished entries archived", name, len(old))
            except lanes.LaneError as exc:
                log.warning("%s: document not tidied: %s", name, exc)


def check_outside(agents: dict[str, dict]) -> None:
    def wake(card: dict) -> None:
        if agents[card["assignee"]].get("wake") and NOTIFY.startswith("telegram:"):
            telegram(card, f"🔔 {card['assignee']}에게 새 일이 있습니다: {card['title']}\n\n"
                           f"{card['assignee']} 채팅에 아래처럼 말하면 바로 시작합니다.\n작업 확인")

    for card, ok, text in outside.check(agents, wake):
        notify(card, Outcome(ok, text))


def google_loop() -> None:
    """Own thread, so the sheet and outside agents stay current while an agent works."""
    while True:
        for step in (check_outside, gdocs.sync, tidy_documents):
            try:
                step(usable_agents())
            except lanes.LaneError as exc:
                log.warning("%s: %s", step.__name__, exc)
            except Exception:
                log.exception("%s error", step.__name__)
        time.sleep(SHEET_SECONDS)


def process(card: dict, agent: dict) -> None:
    task_id, name = card["id"], card["assignee"]
    lanes.kanban("claim", "--ttl", str(agent["timeout_minutes"] * 60 + CLAIM_MARGIN_SECONDS), task_id)
    log.info("%s claimed for %s", task_id, name)
    run_id = lanes.query("SELECT current_run_id FROM tasks WHERE id = ?", (task_id,))[0]["current_run_id"]
    try:
        # One folder per kind: codex can plant symlinks or config that another CLI would then trust.
        work = lanes.WORK_DIR / task_id / agent["kind"]
        work.mkdir(parents=True, exist_ok=True)
        job = works.prepare(task_id, work)
        agent = agent | {"photos": job == "write" and agent["kind"] == "claude"}
        prompt = build_prompt(name, agent, lanes.kanban("context", task_id), save_history(name, agent, work))
        outcome = run_cli(agent, prompt, task_id, work, lambda: owns_run(task_id, run_id))
    except Exception as exc:  # any bug here must surface on the card, not strand it in `running`
        log.exception("%s crashed", task_id)
        outcome = Outcome(False, f"러너 오류: {type(exc).__name__}: {exc}")
    if outcome.lost or not record(task_id, run_id, outcome):
        log.info("%s was stopped", task_id)
        return
    log.info("%s %s", task_id, "done" if outcome.ok else "blocked")
    if outcome.ok and agent["doc"]:
        write_document(card, agent, outcome)
    notify(card, outcome)


def block_orphans(agents: dict[str, dict]) -> None:
    """Cards left `running` by a previous runner: ask the user instead of silently running them twice."""
    for row in lanes.query("SELECT id, assignee FROM tasks WHERE status = 'running'"):
        if row["assignee"] in agents and row["assignee"] not in _working:
            lanes.block(row["id"], "러너 재시작: 실행 중에 러너가 멈췄습니다. 확인하고 다시 시도하세요")


def tell_work(job: dict, text: str) -> None:
    if NOTIFY.startswith("telegram:"):
        telegram({"id": job["id"]}, text)


_working: dict[str, threading.Thread] = {}  # agent -> its card's thread
_sweep = threading.Event()  # cards may be stranded in `running`: at start, or after a failed claim or record
_sweep.set()


def work_on(card: dict, agent: dict) -> None:
    try:
        process(card, agent)
    except Exception:  # e.g. the claim or the final record failed
        log.exception("%s: card error", card["id"])
        time.sleep(30)
        _sweep.set()
    finally:
        _working.pop(card["assignee"], None)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    threading.Thread(target=google_loop, daemon=True).start()
    while True:
        try:
            agents = usable_agents()
            if _sweep.is_set():
                block_orphans(agents)  # cleared only after it worked: a busy board means another try
                _sweep.clear()
                continue  # the sweep takes seconds: re-read the registry before picking a card
            works.advance(tell_work)
            free = {n: a for n, a in agents.items() if n not in _working}
            if len(_working) < MAX_PARALLEL and (card := next_card(free)):
                name = card["assignee"]
                _working[name] = threading.Thread(target=work_on, args=(card, agents[name]), daemon=True)
                _working[name].start()
                continue
        except Exception:  # the service must outlive any single card
            log.exception("card loop error")
            time.sleep(30)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    openrouter_main(sys.argv[2]) if sys.argv[1:2] == ["openrouter"] else main()
