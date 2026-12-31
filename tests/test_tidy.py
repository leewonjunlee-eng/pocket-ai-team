import time

import outside
import tidy

NOW = time.time()


def card(status, body="", completed=None):
    return {"id": "t_aaaa", "title": "t", "body": body, "assignee": "muse", "status": status, "completed_at": completed}


def test_what_stays(monkeypatch):
    monkeypatch.setattr(outside, "ticket_for", lambda c: f"{c['id']}-111111")
    ticket, note = "2026-12-22 10:00 · 지시 t_aaaa-111111 · muse · x", "2026-12-22 10:00 · 원고"
    keep = lambda heading, *cards: tidy.keep(heading, "muse", {c["id"]: c for c in cards}, NOW)
    assert keep(ticket, card("ready")) and keep(ticket, card("blocked"))
    assert not keep(ticket.replace("111111", "222222"), card("ready"))  # replaced by a newer version
    assert not keep(ticket, card("done", completed=NOW - 3600))
    assert keep(ticket, card("done", completed=NOW - 60))
    assert keep(ticket, card("done", completed=1), card("ready", "t_aaaa 참고") | {"id": "t_bbbb"})
    assert keep(note, card("ready")) and not keep(note, card("done", completed=1))


def test_entries_need_the_heading_style():
    def line(start, text, style="NORMAL_TEXT"):
        return {"startIndex": start, "endIndex": start + len(text), "paragraph": {
            "elements": [{"textRun": {"content": text}}], "paragraphStyle": {"namedStyleType": style}}}
    heading = "2026-12-22 10:00 · 지시 t_aaaa-1 · x\n"
    found = tidy.entries([line(1, "머리말\n"), line(5, heading, "HEADING_2"), line(50, heading), line(90, "끝\n")])
    assert len(found) == 1 and found[0][:2] == (5, 92)
