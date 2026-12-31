"""Google Docs/Sheets for the lanes. Agents never see the key: the runner reads and appends for them.

One spreadsheet is the overview (rows <-> Kanban cards) and each agent may have one document.
Only files shared with the service account are reachable.  CLI for the orchestrator (Hermes):
    gdocs.py read <agent | document link>
    gdocs.py append <agent | document link> <title>     (text on stdin; always adds at the end)
    gdocs.py sheet                                      (overview rows as JSON)
"""
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import lanes

log = logging.getLogger("gdocs")
KEY_FILE = os.environ.get("GOOGLE_KEY_FILE", str(lanes.HOME / ".config/agent-docs-sa.json"))
SCOPES = ["https://www.googleapis.com/auth/documents", "https://www.googleapis.com/auth/spreadsheets"]
DOCS_URL = "https://docs.googleapis.com/v1/documents/"
SHEETS_URL = "https://sheets.googleapis.com/v4/spreadsheets/"
TIMEOUT_SECONDS = 30
MAX_DOC_CHARS = 20_000  # what an agent gets of its document: the end, where the newest entries are
KST = timezone(timedelta(hours=9))

TASK_TAB, AGENT_TAB = "작업", "에이전트"
TASK_HEADER = ["상태", "담당", "할 일", "자세한 내용", "결과 요약", "문서", "카드 ID", "갱신 시각"]
AGENT_HEADER = ["이름", "종류", "잘하는 일", "문서", "사용"]
STATUS, AGENT, TITLE, DETAIL, SUMMARY, DOC, CARD, UPDATED = range(8)
REQUESTED, ACCEPTING, NEEDS_USER = "요청", "접수 중", "확인 필요"
LABELS = {"triage": "분류 대기", "todo": "선행 작업 대기", "scheduled": "예약됨", "ready": "대기", "running": "진행 중",
          "blocked": NEEDS_USER, "review": "검토", "done": "완료"}
INTERRUPTED = "접수가 중간에 끊겼습니다. 같은 일이 아래 새 줄로 생기지 않았다면 상태를 다시 '요청'으로 바꾸세요"
SUMMARY_CHARS = 500
CARD_LIMIT = 200
AGENT_ROWS = 50

_session: AuthorizedSession | None = None


def _call(method: str, url: str, **kwargs) -> dict:
    global _session
    try:
        if _session is None:
            _session = AuthorizedSession(service_account.Credentials.from_service_account_file(KEY_FILE, scopes=SCOPES))
        response = _session.request(method, url, timeout=TIMEOUT_SECONDS, **kwargs)
        data = response.json()
    except (OSError, ValueError, GoogleAuthError, requests.RequestException) as exc:
        raise lanes.LaneError(f"구글에 연결하지 못했습니다: {type(exc).__name__}") from exc
    if response.status_code != 200:
        message = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else ""
        hint = " (서비스 계정에 편집자로 공유했는지 확인하세요)" if response.status_code in (403, 404) else ""
        raise lanes.LaneError(f"구글 오류 {response.status_code}: {message[:200]}{hint}")
    return data


# --- documents -----------------------------------------------------------------------------------

def _elements_text(content: list[dict]) -> str:
    out = []
    for element in content:
        if "paragraph" in element:
            out += [run.get("textRun", {}).get("content", "") for run in element["paragraph"].get("elements", [])]
        for row in element.get("table", {}).get("tableRows", []):
            cells = [_elements_text(cell.get("content", [])).strip() for cell in row.get("tableCells", [])]
            out.append(" | ".join(cells) + "\n")
    return "".join(out)


def read_doc(doc_id: str) -> str:
    return _elements_text(_call("GET", DOCS_URL + doc_id)["body"]["content"]).strip()


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2  # the unit of Docs indexes


def entry_requests(start: int, heading: str, text: str) -> list[dict]:
    """Insert `heading` + `text` at `start`, turning Markdown headings into real ones."""
    lines = [(heading, "HEADING_2")]
    fenced = False
    for line in text.replace("\r", "").split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            lines.append((line, "NORMAL_TEXT"))
            continue
        match = re.match(r"#{1,6}\s+(.*)", line)
        plain = re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", lambda m: m[1] or m[2], match[1] if match else line)
        lines.append((re.sub(r"^(\s*)[-*]\s+", r"\1• ", plain), "HEADING_3" if match else "NORMAL_TEXT"))
    body = "\n" + "\n".join(line for line, _ in lines) + "\n"
    requests_ = [{"insertText": {"location": {"index": start}, "text": body}}]
    index = start + 1
    for line, style in lines:
        end = index + _utf16(line) + 1
        requests_.append({"updateParagraphStyle": {"range": {"startIndex": index, "endIndex": end},
                                                   "paragraphStyle": {"namedStyleType": style}, "fields": "namedStyleType"}})
        index = end
    return requests_


def append_doc(doc_id: str, title: str, text: str) -> None:
    """Add an entry at the end. Existing text is never touched, even if someone is typing."""
    heading = f"{datetime.now(KST):%Y-%m-%d %H:%M} · {' '.join(title.split())}"
    clean = re.sub(r"[\x00-\x08\x0b-\x1f\ue000-\uf8ff]", "", text)  # Docs drops these, which would shift the indexes
    for attempt in range(3):
        doc = _call("GET", DOCS_URL + doc_id)
        start = doc["body"]["content"][-1]["endIndex"] - 1
        try:
            _call("POST", f"{DOCS_URL}{doc_id}:batchUpdate",
                  json={"requests": entry_requests(start, heading, clean),
                        "writeControl": {"requiredRevisionId": doc["revisionId"]}})
            return
        except lanes.LaneError as exc:
            if "구글 오류 400" not in str(exc) or attempt == 2:  # 400: edited since we read it
                raise
            time.sleep(2)


PHOTO_LINE_RE = re.compile(r"\[사진 (\d+)(?::[^\]]*)?\]")


def illustrate(doc_id: str, title: str, photos: dict[int, str]) -> None:
    """In the newest entry whose heading contains `title`, every line `[사진 n]` becomes that picture."""
    doc = _call("GET", DOCS_URL + doc_id)
    content = doc["body"]["content"]
    first = max(i for i, e in enumerate(content) if title in _elements_text([e]))
    lines = [(e["startIndex"], e["endIndex"], int(m[1])) for e in content[first:]
             if (m := PHOTO_LINE_RE.fullmatch(_elements_text([e]).strip()))]
    requests_ = []
    for start, end, number in reversed(lines):  # from the end, so earlier indexes stay valid
        requests_ += [{"deleteContentRange": {"range": {"startIndex": start, "endIndex": end - 1}}},
                      {"insertInlineImage": {"location": {"index": start}, "uri": photos[number],
                                             "objectSize": {"width": {"magnitude": 380, "unit": "PT"}}}}]
    _call("POST", f"{DOCS_URL}{doc_id}:batchUpdate",
          json={"requests": requests_, "writeControl": {"requiredRevisionId": doc["revisionId"]}})


# --- overview sheet ------------------------------------------------------------------------------

def read_rows(sheet: str, tab: str, width: int) -> list[list[str]]:
    data = _call("GET", f"{SHEETS_URL}{sheet}/values/{tab}!A2:{chr(64 + width)}")
    return [[str(cell) for cell in row] + [""] * (width - len(row)) for row in data.get("values", [])]


def _write(sheet: str, ranges: list[tuple[str, list[list[str]]]]) -> None:
    if ranges:  # RAW: text from agents can never become a formula
        _call("POST", f"{SHEETS_URL}{sheet}/values:batchUpdate", json={
            "valueInputOption": "RAW", "data": [{"range": r, "values": v} for r, v in ranges]})


def cards(agents: dict[str, dict]) -> list[dict]:
    if not agents:
        return []
    marks = ",".join("?" * len(agents))
    return lanes.query(
        "SELECT id, title, body, assignee, status, COALESCE(NULLIF(result, ''), (SELECT summary FROM task_runs "
        "WHERE task_id = tasks.id ORDER BY id DESC LIMIT 1), '') AS summary FROM tasks "
        f"WHERE status != 'archived' AND assignee IN ({marks}) ORDER BY status = 'done', created_at DESC LIMIT ?",
        (*agents, CARD_LIMIT))[::-1]


def doc_link(agent: dict | None) -> str:
    return f"https://docs.google.com/document/d/{agent['doc']}/edit" if agent and agent.get("doc") else ""


def plan(rows: list[list[str]], board: list[dict], agents: dict[str, dict], now: str) -> tuple[list, list]:
    """(cell updates, new rows) that make the sheet match the board. The user's own columns are left alone."""
    by_card = {row[CARD]: (n, row) for n, row in enumerate(rows, start=2) if row[CARD]}
    updates, new = [], []
    for card in board:
        label, link = LABELS.get(card["status"], card["status"]), doc_link(agents.get(card["assignee"]))
        summary = card["summary"][:SUMMARY_CHARS] if card["status"] in ("done", "blocked") else ""
        if card["id"] not in by_card:
            new.append([label, card["assignee"], card["title"], (card["body"] or "")[:SUMMARY_CHARS], summary, link,
                        card["id"], now])
            continue
        n, row = by_card[card["id"]]
        if [row[STATUS], row[AGENT], row[SUMMARY], row[DOC]] != [label, card["assignee"], summary, link]:
            updates += [(f"{TASK_TAB}!A{n}:B{n}", [[label, card["assignee"]]]),
                        (f"{TASK_TAB}!E{n}:F{n}", [[summary, link]]), (f"{TASK_TAB}!H{n}", [[now]])]
    return updates, new


def _accept(sheet: str, row: list[str], agents: dict[str, dict]) -> None:
    """One `요청` row -> one card. The row is marked first, so a crash can never create the card twice."""
    def find(status: str) -> int:
        for n, current in enumerate(read_rows(sheet, TASK_TAB, len(TASK_HEADER)), start=2):
            if current[STATUS].strip() == status and not current[CARD] and current[AGENT:SUMMARY] == row[AGENT:SUMMARY]:
                return n  # looked up again before each write: the user may have moved the row
        raise lanes.LaneError("시트에서 요청한 줄을 찾지 못했습니다")

    name, title = row[AGENT].strip(), " ".join(row[TITLE].split())[:200]
    if not title or name not in agents or not agents[name]["enabled"]:
        problem = "할 일을 적어 주세요" if not title else "담당에 '에이전트' 탭의 이름을 적어 주세요"
        n = find(REQUESTED)
        _write(sheet, [(f"{TASK_TAB}!A{n}", [[NEEDS_USER]]), (f"{TASK_TAB}!E{n}", [[f"{problem}. 고친 뒤 상태를 다시 '요청'으로 바꾸세요"]])])
        return
    _write(sheet, [(f"{TASK_TAB}!A{find(REQUESTED)}", [[ACCEPTING]])])
    card = json.loads(lanes.kanban("create", "--body-file", "-", "--assignee", name, "--created-by", "sheet",
                                   "--json", "--", title, stdin=row[DETAIL].strip()))["id"]
    n = find(ACCEPTING)
    _write(sheet, [(f"{TASK_TAB}!A{n}", [[LABELS["ready"]]]), (f"{TASK_TAB}!E{n}", [[""]]), (f"{TASK_TAB}!G{n}", [[card]])])
    log.info("sheet row -> %s", card)


def sync(agents: dict[str, dict]) -> None:
    sheet = lanes.google().get("sheet")
    if not sheet:
        return
    width = len(TASK_HEADER)
    rows = read_rows(sheet, TASK_TAB, width)
    # Only this thread accepts rows, so one still marked here was cut short (crash, Hermes error, row edited meanwhile).
    _write(sheet, [(f"{TASK_TAB}!{cell}{n}", [[text]]) for n, row in enumerate(rows, start=2)
                   if row[STATUS] == ACCEPTING and not row[CARD]
                   for cell, text in (("A", NEEDS_USER), ("E", INTERRUPTED))])
    for row in rows:
        if row[STATUS].strip() == REQUESTED and not row[CARD]:
            _accept(sheet, row, agents)
    # ponytail: a row moved by hand in the ~1 s between this read and the write gets the wrong cells until the next pass
    board = cards(agents)
    updates, new = plan(read_rows(sheet, TASK_TAB, width), board, agents, f"{datetime.now(KST):%Y-%m-%d %H:%M}")
    _write(sheet, updates)
    if new:
        _call("POST", f"{SHEETS_URL}{sheet}/values/{TASK_TAB}!A1:H1:append",
              params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"}, json={"values": new})
    roster = [[n, a["kind"], a["description"], doc_link(a), "사용 중" if a["enabled"] else "꺼짐"] for n, a in agents.items()]
    shown = read_rows(sheet, AGENT_TAB, len(AGENT_HEADER))
    if [r for r in shown if any(r)] != roster:
        blank = [[""] * len(AGENT_HEADER)] * max(0, len(shown) - len(roster))
        _write(sheet, [(f"{AGENT_TAB}!A2:E{len(roster) + len(blank) + 1}", (roster + blank))])


def main(argv: list[str]) -> None:
    if argv[:1] == ["sheet"] and len(argv) == 1:
        rows = read_rows(lanes.google().get("sheet") or sys.exit("시트가 설정되지 않았습니다"), TASK_TAB, len(TASK_HEADER))
        print(json.dumps([dict(zip(TASK_HEADER, row)) for row in rows], ensure_ascii=False, indent=1))
        return
    if len(argv) != {"read": 2, "append": 3}.get(argv[0] if argv else "", -1):
        sys.exit(__doc__)
    agent = lanes.load_agents().get(argv[1])
    doc = agent.get("doc") if agent else lanes.doc_id(argv[1])
    if not doc:
        sys.exit("이 에이전트에는 문서가 없습니다")
    if argv[0] == "read":
        print(read_doc(doc))
    else:
        append_doc(doc, argv[2], sys.stdin.read())
        print("문서 끝에 추가했습니다")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except lanes.LaneError as error:
        sys.exit(str(error))
