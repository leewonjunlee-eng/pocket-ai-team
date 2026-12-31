"""Keeps each agent's Google document down to its current work.

Finished entries move to ~/agent-lanes/archive/<agent>.md (results also stay on their cards; Google keeps the document's
version history). The runner calls this every few minutes.  By hand:  python tidy.py [--dry-run] [agent ...]
"""
import re
import sys
import time
from datetime import datetime

import gdocs
import lanes
import outside

ARCHIVE = lanes.LANES_DIR / "archive"
ANSWER_GRACE_SECONDS = 600  # agents re-read the document to check what they just wrote
NOTE_GRACE_SECONDS = 24 * 3600
HEADING_RE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d) · (.*)")
TICKET_RE = re.compile(r"지시 ((t_[0-9a-f]+)-\w+) ·")
GUIDE_MARK = "[일하는 법]"
GUIDE = f"""{GUIDE_MARK} 이 문서에는 지금 할 일만 남아 있다. 끝난 지시는 총괄이 자동으로 치우니 직접 지우지 마라.
1. 아래에서 답이 없는 "지시 접수번호" 항목을 찾아 처리한다. 하나도 없으면 "할 일 없음"이라고만 답한다.
2. 끝나면 문서 맨 끝에 [접수번호 {outside.DONE}] 결과 [접수번호 끝] 형식으로 적는다. 물어볼 것이 있으면 {outside.DONE} 대신 {outside.QUESTION}으로 적는다.
"""


def keep(heading: str, name: str, board: dict[str, dict], now: float) -> bool:
    """Whether an entry is still needed. `board`: every card assigned to this agent, by id."""
    open_cards = [c for c in board.values() if c["status"] not in ("done", "archived")]
    date, title = HEADING_RE.fullmatch(heading).groups()
    if match := TICKET_RE.match(title):
        ticket, card = match[1], board.get(match[2])
        if card in open_cards:
            return outside.ticket_for(card) == ticket  # an older version was replaced by a newer instruction
        if card and now - (card["completed_at"] or 0) < ANSWER_GRACE_SECONDS:
            return True
        return any(match[2] in (c["body"] or "") for c in open_cards)
    written = datetime.strptime(date, "%Y-%m-%d %H:%M").replace(tzinfo=gdocs.KST).timestamp()
    return bool(open_cards) or now - written < NOTE_GRACE_SECONDS  # notes may belong to any open card


def entries(content: list[dict]) -> list[tuple[int, int, str, str]]:
    """(start, end, heading, text) of each dated entry. Text above the first one is the document's own header."""
    found: list[list] = []
    for element in content:
        text = gdocs._elements_text([element])
        style = element.get("paragraph", {}).get("paragraphStyle", {}).get("namedStyleType")
        if style == "HEADING_2" and HEADING_RE.fullmatch(text.strip()):
            found.append([element["startIndex"], element["endIndex"], text.strip(), text])
        elif found:
            found[-1][1] = element["endIndex"]
            found[-1][3] += text
    return [tuple(entry) for entry in found]


def tidy(name: str, agent: dict, dry_run: bool = False) -> list[str]:
    """Archive and remove finished entries; returns their headings."""
    board = {c["id"]: c for c in lanes.query(
        "SELECT id, title, body, assignee, status, completed_at FROM tasks WHERE assignee = ?", (name,))}
    doc = gdocs._call("GET", gdocs.DOCS_URL + agent["doc"])
    content = doc["body"]["content"]
    found, now = entries(content), time.time()
    old = [e for e in found if not keep(e[2], name, board, now)]
    guide = agent["kind"] == lanes.EXTERNAL and GUIDE_MARK not in gdocs._elements_text(content)
    if dry_run or not (old or guide):
        return [e[2] for e in old]
    last = content[-1]["endIndex"] - 1  # Google does not allow deleting the final line break
    requests = [{"deleteContentRange": {"range": {"startIndex": start, "endIndex": min(end, last)}}}
                for start, end, *_ in reversed(old) if min(end, last) > start]
    if guide:  # above the entries, and after the deletions, so the indexes still hold
        at = found[0][0] if found else last
        requests += [{"insertText": {"location": {"index": at}, "text": GUIDE}},
                     {"updateParagraphStyle": {"range": {"startIndex": at, "endIndex": at + gdocs._utf16(GUIDE)},
                                               "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "fields": "namedStyleType"}}]
    if old:  # saved first: a failed deletion only means the entry is archived twice
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        with (ARCHIVE / f"{name}.md").open("a", encoding="utf-8") as file:
            file.write("".join(f"\n## {text.strip()}\n" for *_, text in old))
    # The revision check makes Google refuse this if anyone wrote meanwhile; the next pass tries again.
    gdocs._call("POST", f"{gdocs.DOCS_URL}{agent['doc']}:batchUpdate",
                json={"requests": requests, "writeControl": {"requiredRevisionId": doc["revisionId"]}})
    return [e[2] for e in old]


def history(name: str, agent: dict) -> str:
    """Everything this agent has written so far, oldest first."""
    archived = ARCHIVE / f"{name}.md"
    past = archived.read_text(encoding="utf-8") if archived.exists() else ""
    return f"{past}\n{gdocs.read_doc(agent['doc'])}".strip()


if __name__ == "__main__":
    names, dry = [a for a in sys.argv[1:] if a != "--dry-run"], "--dry-run" in sys.argv
    for agent_name, entry in lanes.load_agents().items():
        if entry.get("doc") and (not names or agent_name in names):
            done = tidy(agent_name, entry, dry)
            print(f"{agent_name}: {'정리 대상' if dry else '정리함'} {len(done)}개")
            print("".join(f"  - {h}\n" for h in done) if dry else "", end="")
