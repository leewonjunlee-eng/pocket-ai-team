"""Agent lanes: registry rules, task API, runner lifecycle against a real SQLite board and fake CLIs.  Run: pytest -q"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time

os.environ.update(WEB_PASSWORD="pw", SESSION_SECRET="test-secret", COOKIE_SECURE="0", HERMES_API_KEY="dev-key")

import httpx
import pytest

import app as backend
import gdocs
import lanes
import outside
import runner

CSRF = {"X-Requested-With": "hermes-web"}
AGENT = {"kind": "claude", "model": "", "description": "", "instructions": "", "doc": "", "timeout_minutes": 1, "enabled": True}
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A minimal board plus a stand-in for `hermes kanban` that applies the same transitions."""
    db = tmp_path / "kanban.db"
    conn = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    conn.executescript("""
        CREATE TABLE tasks (id TEXT, title TEXT, body TEXT, assignee TEXT, status TEXT, priority INT DEFAULT 0,
          created_by TEXT, created_at INT DEFAULT 1, started_at INT, completed_at INT, result TEXT, current_run_id INT, block_kind TEXT);
        CREATE TABLE task_comments (id INTEGER PRIMARY KEY, task_id TEXT, author TEXT, body TEXT, created_at INT);
        CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, profile TEXT, status TEXT, outcome TEXT,
          summary TEXT, error TEXT, started_at INT, ended_at INT);
        CREATE TABLE task_events (id INTEGER PRIMARY KEY, task_id TEXT, kind TEXT);""")
    calls: list[tuple] = []

    def kanban(*args, stdin=None):
        calls.append((*args, stdin) if stdin is not None else args)
        verb = args[0]
        if verb == "create":
            conn.execute("INSERT INTO tasks (id, title, body, assignee, status, created_by) VALUES (?,?,?,?,'ready','web')",
                         ("t_0001", args[-1], stdin, args[args.index("--assignee") + 1]))
            return json.dumps({"id": "t_0001"})
        if verb == "claim":
            conn.execute("UPDATE tasks SET status='running', current_run_id=1 WHERE id=?", (args[-1],))
        if verb == "complete":
            conn.execute("UPDATE tasks SET status='done', current_run_id=NULL, result=? WHERE id=?",
                         (args[2].removeprefix("--result="), args[-1]))
        if verb == "block":
            conn.execute("UPDATE tasks SET status='blocked', current_run_id=NULL, block_kind=? WHERE id=?",
                         (args[1].removeprefix("--kind="), args[2]))
        if verb == "unblock":
            conn.execute("UPDATE tasks SET status='ready' WHERE id=?", (args[-1],))
            conn.execute("INSERT INTO task_events (task_id, kind) VALUES (?, 'unblocked')", (args[-1],))
        return "card text"

    monkeypatch.setattr(lanes, "KANBAN_DB", db)
    monkeypatch.setattr(lanes, "HERMES_HOME", tmp_path)
    monkeypatch.setattr(lanes, "LANES_DIR", tmp_path / "lanes")
    monkeypatch.setattr(lanes, "REGISTRY", tmp_path / "lanes" / "agents.json")
    monkeypatch.setattr(lanes, "WORK_DIR", tmp_path / "lanes" / "work")
    monkeypatch.setattr(lanes, "kanban", kanban)
    monkeypatch.setattr(runner, "NOTIFY", "")
    monkeypatch.setattr(runner, "isolate", lambda *_: [])  # the fake CLIs live in /tmp
    monkeypatch.setattr(lanes, "GOOGLE", tmp_path / "google.json")
    board = type("Board", (), {"conn": conn, "calls": calls, "path": tmp_path})
    yield board
    conn.close()


@pytest.fixture
async def web(board):
    backend._login_failures.clear()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url="http://web", headers=CSRF) as c:
        assert (await c.post("/api/login", json={"password": "pw"})).status_code == 204
        yield c


def _status(board, task_id="t_0001"):
    return board.conn.execute("SELECT status, result FROM tasks WHERE id=?", (task_id,)).fetchone()


def _fake_cli(board, monkeypatch, name, script):
    path = board.path / name
    path.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    path.chmod(0o755)
    monkeypatch.setattr(runner, name.upper() + "_BIN", str(path))


@pytest.mark.parametrize("name,body", [
    ("Bad Name", AGENT), ("../x", AGENT), ("default", AGENT), ("a", AGENT),
    ("ok", AGENT | {"kind": "shell"}), ("ok", AGENT | {"model": "--dangerously-skip-permissions"}),
    ("ok", AGENT | {"kind": "openrouter"}), ("ok", AGENT | {"timeout_minutes": 0}),
    ("ok", AGENT | {"timeout_minutes": True}), ("ok", AGENT | {"instructions": 3})])
def test_bad_agents_rejected(board, name, body):
    with pytest.raises(lanes.LaneError):
        lanes.valid_agent(name, body)


def test_profile_name_collision_rejected(board):
    (board.path / "profiles" / "cheap").mkdir(parents=True)
    with pytest.raises(lanes.LaneError):
        lanes.valid_agent("cheap", AGENT)
    lanes.save_agents({"cheap": AGENT, "broken": {}, "worse": 3, "fine": AGENT})
    assert list(runner.usable_agents()) == ["fine"]


async def test_task_api_requires_login(board):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url="http://web") as c:
        assert (await c.get("/api/tasks")).status_code == 401
        assert (await c.get("/api/agents")).status_code == 401
        assert (await c.put("/api/agents/x1", json=AGENT)).status_code == 403


async def test_register_create_retry_flow(web, board):
    assert (await web.post("/api/tasks", json={"title": "t", "agent": "nobody"})).status_code == 400
    assert (await web.put("/api/agents/writer", json=AGENT)).status_code == 200
    created = await web.post("/api/tasks", json={"title": "--rm\n x", "body": "본문", "agent": "writer"})
    assert created.status_code == 201
    assert board.calls[-1][-3:] == ("--", "--rm x", "본문")  # a title can't become a flag
    assert [t["title"] for t in (await web.get("/api/tasks")).json()["tasks"]] == ["--rm x"]
    assert (await web.post("/api/tasks/t_0001/stop")).status_code == 200
    assert (await web.post("/api/tasks/t_0001/retry", json={"text": "이렇게"})).status_code == 200
    assert board.calls[-1] == ("unblock", "--reason=사용자: 이렇게", "t_0001")
    detail = (await web.get("/api/tasks/t_0001")).json()
    assert detail["task"]["status"] == "ready" and detail["files"] == []
    assert (await web.get("/api/tasks/t_ffff")).status_code == 404
    assert (await web.get("/api/tasks/--help")).status_code == 400
    assert (await web.post("/api/tasks/t_0001/explode")).status_code == 400
    board.conn.execute("UPDATE tasks SET status='done'")
    assert (await web.delete("/api/agents/writer")).status_code == 200


def test_next_card_only_takes_enabled_agents(board):
    board.conn.execute("INSERT INTO tasks (id, title, assignee, status) VALUES ('t_0001','x','a1','ready')")
    assert runner.next_card({"a1": AGENT | {"enabled": False}}) is None
    assert runner.next_card({"a1": AGENT})["id"] == "t_0001"


def test_failure_labels():
    assert runner.failure_reason("You've hit your usage limit").startswith("한도 대기")
    assert runner.failure_reason("401 Unauthorized").startswith("로그인 필요")
    assert runner.failure_reason("").startswith("실행 실패")
    assert not runner.claude_outcome('{"subtype":"success","is_error":true,"result":"x"}', "").ok
    assert not runner.claude_outcome("[]", "").ok


def test_orphans_are_blocked_not_rerun(board):
    board.conn.execute("INSERT INTO tasks (id, title, assignee, status) VALUES ('t_0001','x','a1','running'),"
                       "('t_0002','x','cheap','running')")
    runner.block_orphans({"a1": AGENT})
    assert _status(board)[0] == "blocked" and _status(board, "t_0002")[0] == "running"


def _card(board, kind="claude"):
    board.conn.execute("INSERT INTO tasks (id, title, assignee, status, created_by) VALUES ('t_0001','x','a1','ready','web')")
    return runner.next_card({"a1": AGENT}), AGENT | {"kind": kind}


@posix_only
def test_claude_success_and_env_is_scrubbed(board, monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "leak")
    _fake_cli(board, monkeypatch, "claude",
              'cat > got.txt; env > env.txt; echo \'{"subtype":"success","is_error":false,"result":"- 결과"}\'')
    runner.process(*_card(board))
    assert _status(board) == ("done", "- 결과")
    work = lanes.WORK_DIR / "t_0001" / "claude"
    assert "card text" in (work / "got.txt").read_text() and "leak" not in (work / "env.txt").read_text()


@posix_only
def test_codex_failure_blocks(board, monkeypatch):
    _fake_cli(board, monkeypatch, "codex", "echo 'usage limit' >&2; exit 1")
    runner.process(*_card(board, "codex"))
    assert _status(board)[0] == "blocked" and board.calls[-1][3].startswith("한도 대기")


@posix_only
@pytest.mark.parametrize("stopped", [True, False])
def test_stop_and_timeout_kill_the_process_tree(board, monkeypatch, stopped):
    _fake_cli(board, monkeypatch, "claude", "sleep 60 & echo $! > child.pid; wait")
    card, agent = _card(board)
    pid_file = lanes.WORK_DIR / "t_0001" / "claude" / "child.pid"
    if stopped:
        monkeypatch.setattr(runner, "owns_run", lambda *_: not pid_file.exists())
    else:
        agent = agent | {"timeout_minutes": 0.01}
        monkeypatch.setattr(runner, "CLAIM_MARGIN_SECONDS", 1)
    started = time.monotonic()
    runner.process(card, agent)
    assert time.monotonic() - started < 20
    assert _status(board)[0] == ("running" if stopped else "blocked")  # stopped: the web already moved the card
    time.sleep(0.5)
    stat = f"/proc/{pid_file.read_text().strip()}/stat"
    assert not os.path.exists(stat) or " Z " in open(stat).read()


def test_repeated_blocks_alternate_kind(board):
    _card(board)
    kinds = []
    for _ in range(3):
        lanes.block("t_0001", "이유")
        kinds.append(board.calls[-1][1])
    assert kinds == ["--kind=needs_input", "--kind=capability", "--kind=needs_input"]


def test_claude_ignores_work_dir_settings():
    argv = runner.command(AGENT, None, None)
    assert argv[argv.index("--setting-sources") + 1] == "" and "--restricted" in argv


def test_record_retries_and_strips_nul(board, monkeypatch):
    _card(board)
    board.conn.execute("UPDATE tasks SET status='running', current_run_id=1")
    monkeypatch.setattr(runner, "RECORD_RETRY_SECONDS", 0)
    real, failures = lanes.kanban, iter([True, True, False])

    def flaky(*args, **kwargs):
        if next(failures):
            raise lanes.LaneError("busy")
        return real(*args, **kwargs)

    monkeypatch.setattr(lanes, "kanban", flaky)
    assert runner.record("t_0001", 1, runner.Outcome(True, "a\0b"))
    assert _status(board) == ("done", "ab")
    assert not runner.record("t_0001", 1, runner.Outcome(True, "late"))  # the run is over: never overwrite


DOC = "1AbCdEfGhIjKlMnOpQrStUvWxYz_-0123456789"


def test_doc_links():
    for link in (DOC, f"https://docs.google.com/document/d/{DOC}/edit?tab=t.0", f"https://docs.google.com/document/u/1/d/{DOC}"):
        assert lanes.doc_id(link) == DOC
    for link in ("https://evil.example/document/d/" + DOC, "../" + DOC, "short"):
        with pytest.raises(lanes.LaneError):
            lanes.doc_id(link)


def test_entry_indexes_count_utf16_and_convert_markdown():
    insert, title, first, *_, code = gdocs.entry_requests(10, "제목 🙂", "## 소제목\n- **굵게** `x`\n```\n# 코드\n```")
    text = insert["insertText"]["text"]
    assert text == "\n제목 🙂\n소제목\n• 굵게 x\n# 코드\n"
    styles = [r["updateParagraphStyle"] for r in (title, first, code)]
    assert [s["paragraphStyle"]["namedStyleType"] for s in styles] == ["HEADING_2", "HEADING_3", "NORMAL_TEXT"]
    assert styles[0]["range"] == {"startIndex": 11, "endIndex": 17}  # the emoji is two UTF-16 units
    assert code["updateParagraphStyle"]["range"]["endIndex"] == 10 + gdocs._utf16(text)


class FakeSheet:
    """Stands in for the Sheets values API."""
    def __init__(self, rows):
        self.tabs = {gdocs.TASK_TAB: rows, gdocs.AGENT_TAB: []}

    def __call__(self, method, url, json=None, params=None):
        if method == "GET":
            tab = url.split("/values/")[1].split("!")[0]
            return {"values": [list(r) for r in self.tabs[tab]]}
        if url.endswith(":append"):
            self.tabs[gdocs.TASK_TAB] += json["values"]
            return {}
        assert json["valueInputOption"] == "RAW"
        for item in json["data"]:
            tab, cells = item["range"].split("!")
            start = cells.split(":")[0]
            for r, values in enumerate(item["values"]):
                rows, n, c = self.tabs[tab], int(start[1:]) - 2 + r, ord(start[0]) - 65
                while len(rows) <= n:
                    rows.append([])
                rows[n] += [""] * (c + len(values) - len(rows[n]))
                rows[n][c:c + len(values)] = values
        return {}


def test_sheet_request_becomes_one_card_and_follows_it(board, monkeypatch):
    agents = {"a1": AGENT | {"doc": DOC}}
    sheet = FakeSheet([["요청", "a1", "--제목", "본문"], ["요청", "누구", "일"], ["", "", "내 메모"]])
    monkeypatch.setattr(gdocs, "_call", sheet)
    lanes.GOOGLE.write_text('{"sheet": "s"}')
    gdocs.sync(agents)
    gdocs.sync(agents)
    rows = sheet.tabs[gdocs.TASK_TAB]
    assert [c[0] for c in board.calls] == ["create"] and board.calls[0][-2:] == ("--제목", "본문")
    assert len(rows) == 3 and rows[0][0] == "대기" and rows[0][6] == "t_0001" and DOC in rows[0][5]
    assert rows[1][0] == "확인 필요" and rows[2][:3] == ["", "", "내 메모"]
    board.conn.execute("UPDATE tasks SET status='done', result='=끝'")
    board.conn.execute("INSERT INTO tasks (id, title, assignee, status) VALUES ('t_0002','웹에서 만든 일','a1','running')")
    rows.reverse()  # the user sorted the sheet
    gdocs.sync(agents)
    assert rows[2][0] == "완료" and rows[2][4] == "=끝" and rows[2][3] == "본문"
    assert rows[3][:3] == ["진행 중", "a1", "웹에서 만든 일"]
    assert sheet.tabs[gdocs.AGENT_TAB][0][0] == "a1"


@posix_only
def test_document_failure_keeps_the_result(board, monkeypatch):
    def broken(*_):
        raise lanes.LaneError("구글 오류 403")
    monkeypatch.setattr(gdocs, "read_doc", lambda _: "이전 기록")
    monkeypatch.setattr(gdocs, "append_doc", broken)
    _fake_cli(board, monkeypatch, "claude", 'cat > got.txt; echo \'{"subtype":"success","is_error":false,"result":"ok"}\'')
    card, agent = _card(board)
    runner.process(card, agent | {"doc": DOC})
    assert _status(board)[0] == "done" and board.calls[-1][0] == "comment"
    work = lanes.WORK_DIR / "t_0001" / "claude"
    assert "이전 기록" in (work / runner.HISTORY_FILE).read_text() and "이전 기록" not in (work / "got.txt").read_text()


def test_interrupted_row_is_reported_and_not_created_again(board, monkeypatch):
    sheet = FakeSheet([["접수 중", "a1", "일"]])
    monkeypatch.setattr(gdocs, "_call", sheet)
    lanes.GOOGLE.write_text('{"sheet": "s"}')
    gdocs.sync({"a1": AGENT})
    assert not board.calls and sheet.tabs[gdocs.TASK_TAB][0][0] == "확인 필요"


def test_unreadable_document_does_not_stop_the_card(monkeypatch, tmp_path):
    def broken(_):
        raise lanes.LaneError("구글 오류 503")
    monkeypatch.setattr(gdocs, "read_doc", broken)
    assert runner.save_history("a1", {"doc": DOC}, tmp_path) == [] and not (tmp_path / runner.HISTORY_FILE).exists()


async def test_outside_agent_gets_a_prompt_and_works_through_its_document(web, board, monkeypatch):
    body = AGENT | {"kind": "external"}
    assert (await web.put("/api/agents/pickle", json=body)).status_code == 400  # no document and no spare one
    lanes.GOOGLE.write_text(json.dumps({"sheet": "s", "spare_docs": [DOC]}))
    assert (await web.get("/api/agents")).json()["spare_doc"] == DOC  # the form is filled with it
    agent = (await web.put("/api/agents/pickle", json=body)).json()
    assert agent["doc"] == DOC and lanes.google() == {"sheet": "s", "spare_docs": []}
    assert (await web.get("/api/agents")).json()["spare_doc"] == ""
    prompt = (await web.get("/api/agents/pickle/prompt")).json()["prompt"]
    assert DOC in prompt and "'pickle'" in prompt
    await web.put("/api/agents/writer", json=AGENT)
    assert (await web.get("/api/agents/writer/prompt")).status_code == 404

    doc = [prompt]  # even a pasted prompt is not an answer
    monkeypatch.setattr(gdocs, "read_doc", lambda _: "\n".join(doc))
    monkeypatch.setattr(gdocs, "append_doc", lambda _, title, text: doc.append(f"{title}\n{text}"))
    board.conn.execute("INSERT INTO tasks (id, title, body, assignee, status) VALUES ('t_0001','조사','본문','pickle','ready')")
    agents = runner.usable_agents()
    assert runner.next_card(agents) is None  # never executed here
    assert outside.check(agents) == [] and outside.check(agents) == []
    ticket = re.search(r"지시 (t_0001-\w{6}) · pickle · 조사\n본문$", doc[1])[1]
    assert len(doc) == 2  # delivered once

    board.conn.execute("INSERT INTO task_comments (task_id, author, body) VALUES ('t_0001','hermes','진행 중')")
    assert outside.check(agents) == [] and len(doc) == 2  # a comment is not a new version
    doc.append(f"[{ticket} 질문]\n언제?\n[{ticket} 끝]")
    assert [(ok, text) for _, ok, text in outside.check(agents)] == [(False, "언제?")]
    assert _status(board)[0] == "blocked" and outside.check(agents) == []
    board.conn.execute("INSERT INTO task_comments (task_id, author, body) VALUES ('t_0001','user','내일')")
    lanes.kanban("unblock", "t_0001")
    assert outside.check(agents) == [] and "내일" in doc[-1] and ticket not in doc[-1]  # the old question is not reused
    ticket = re.search(r"지시 (\S+) ·", doc[-1])[1]
    doc.append(f"[{ticket} 완료]\n쓰다 만 답")
    assert outside.check(agents) == []  # still writing
    doc.append(f"[{ticket} 완료]\n결과\n[{ticket} 끝]")
    assert outside.check(agents)[0][1:] == (True, "결과") and _status(board) == ("done", "결과")


def test_reassigned_card_ignores_the_previous_agents_answer(board, monkeypatch):
    doc = []
    monkeypatch.setattr(gdocs, "read_doc", lambda _: "\n".join(doc))
    monkeypatch.setattr(gdocs, "append_doc", lambda _, title, text: doc.append(f"{title}\n{text}"))
    agents = {n: AGENT | {"kind": "external", "doc": DOC} for n in ("pickle", "muse")}
    board.conn.execute("INSERT INTO tasks (id, title, assignee, status) VALUES ('t_0001','조사','pickle','ready')")
    outside.check(agents)
    old = re.search(r"지시 (\S+) ·", doc[0])[1]
    doc.append(f"[{old} 완료]\n피클의 답\n[{old} 끝]")
    board.conn.execute("UPDATE tasks SET assignee='muse'")
    assert outside.check(agents) == [] and "· muse ·" in doc[-1] and _status(board)[0] == "ready"


async def test_adding_an_agent_never_replaces_one(web, board):
    assert (await web.put("/api/agents/writer", json=AGENT | {"new": True})).status_code == 200
    assert (await web.put("/api/agents/writer", json=AGENT | {"new": True, "kind": "codex"})).status_code == 400
    assert lanes.load_agents()["writer"]["kind"] == "claude"


def test_every_agent_has_its_own_document(board):
    second = DOC[:-1] + "X"
    lanes.GOOGLE.write_text(json.dumps({"spare_docs": [DOC, second]}))
    body = AGENT | {"kind": "external"}
    assert lanes.put_agent("pickle", body)["doc"] == DOC
    assert lanes.put_agent("pickle", body)["doc"] == DOC  # saving again keeps it
    with pytest.raises(lanes.LaneError):
        lanes.put_agent("muse", body | {"doc": DOC})
    with pytest.raises(lanes.LaneError):
        lanes.put_agent("coder", AGENT | {"doc": DOC})
    lanes.save_agents({})  # a deleted agent's document is never handed to the next one
    assert lanes.put_agent("muse", body)["doc"] == second
    with pytest.raises(lanes.LaneError):
        lanes.put_agent("third", body)


@pytest.mark.skipif(not shutil.which("bwrap"), reason="needs bubblewrap")
def test_codex_sees_only_its_own_card(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name in ("work/mine", "work/other", ".config"):
        (home / name).mkdir(parents=True)
    for name in ("work/other/secret", ".config/key", "out"):
        (home / name).write_text("비밀")
    monkeypatch.setattr(lanes, "HOME", home)
    seen = subprocess.run([*runner.isolate(home / "work/mine", home / "out"), "sh", "-c",
                           f"echo ok > made; echo done > {home}/out; find {home} -type f; ls /proc | grep -c '^[0-9]'"],
                          capture_output=True, text=True, check=True).stdout.split()
    assert sorted(seen[:-1]) == [f"{home}/out", f"{home}/work/mine/made"] and int(seen[-1]) < 8
    assert (home / "out").read_text() == "done\n" and (home / "work/mine/made").exists()


def test_outside_answer_with_literal_line_breaks():
    one_line = r"$\n[t_1-a 완료]\n첫 줄\n둘째 줄\n[t_1-a 끝]\n"
    assert outside.answer(one_line, "t_1-a") == ("완료", "첫 줄\n둘째 줄")
    assert outside.answer("[t_1-a 완료]\nprint('a\\n')\n끝줄\n[t_1-a 끝]", "t_1-a") == ("완료", "print('a\\n')\n끝줄")
    assert outside.answer(r"[t_1-a 완료]\n[t_1-a 끝]", "t_1-a") is None


def test_new_work_wakes_the_user_once(monkeypatch):
    card = {"id": "t_1234abcd", "title": "조사", "body": "", "assignee": "gemini", "created_by": "default"}
    doc, sent = {"text": ""}, []
    monkeypatch.setattr(lanes, "query", lambda sql, params=(): [card] if "FROM tasks WHERE status" in sql else
                        [{"status": "ready", "assignee": "gemini"}] if sql.startswith("SELECT status, assignee") else [])
    monkeypatch.setattr(outside, "ticket_for", lambda card: "t_1234abcd-0a")
    monkeypatch.setattr(gdocs, "read_doc", lambda _: doc["text"])
    monkeypatch.setattr(gdocs, "append_doc", lambda _, title, text: doc.update(text=title))
    monkeypatch.setattr(runner, "NOTIFY", "telegram:1")
    monkeypatch.setattr(runner, "telegram", lambda card, text: sent.append(text))
    agent = {"kind": "external", "doc": "d", "enabled": True}
    runner.check_outside({"gemini": agent | {"wake": True}})
    runner.check_outside({"gemini": agent | {"wake": True}})
    assert len(sent) == 1 and "gemini" in sent[0] and "작업 확인" in sent[0]
    doc["text"] = ""
    runner.check_outside({"gemini": agent})
    assert len(sent) == 1


@posix_only
def test_history_is_never_written_through_a_link(monkeypatch, tmp_path):
    victim, work = tmp_path / "victim", tmp_path / "work"
    victim.write_text("원본")
    work.mkdir()
    (work / runner.HISTORY_FILE).symlink_to(victim)
    monkeypatch.setattr(runner.tidy, "history", lambda *_: "새 기록")
    runner.save_history("a1", {"doc": DOC}, work)
    assert victim.read_text() == "원본" and (work / runner.HISTORY_FILE).read_text() == "새 기록"


def test_a_card_stopped_while_recording_is_not_reported_as_done(board, monkeypatch):
    _card(board)
    board.conn.execute("UPDATE tasks SET status='running', current_run_id=1")
    monkeypatch.setattr(runner, "RECORD_RETRY_SECONDS", 0)

    def stopped_meanwhile(*args, **kwargs):
        board.conn.execute("UPDATE tasks SET status='blocked', current_run_id=NULL")
        raise lanes.LaneError("busy")
    monkeypatch.setattr(lanes, "kanban", stopped_meanwhile)
    assert not runner.record("t_0001", 1, runner.Outcome(True, "ok"))


async def test_open_cards_never_fall_to_another_agent(web, board):
    assert (await web.put("/api/agents/a1", json=AGENT)).status_code == 200
    _card(board)
    assert (await web.delete("/api/agents/a1")).status_code == 400
    assert (await web.put("/api/agents/a1", json=AGENT | {"kind": "external", "doc": DOC})).status_code == 400
    board.conn.execute("UPDATE tasks SET status='done'")
    assert (await web.delete("/api/agents/a1")).status_code == 200


def test_a_stopped_card_is_not_delivered(monkeypatch):
    card, sent = {"id": "t_1", "title": "x", "body": "", "assignee": "a1"}, []
    monkeypatch.setattr(lanes, "query", lambda sql, params=(): [{"status": "blocked", "assignee": "a1"}] if sql.startswith("SELECT status, assignee") else [])
    monkeypatch.setattr(outside, "ticket_for", lambda card: "t_1-a")
    monkeypatch.setattr(gdocs, "append_doc", lambda *a: sent.append(a))
    assert outside._handle(card, DOC, "", lambda card: None) is None and not sent
