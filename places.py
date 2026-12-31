"""Notes on restaurants (~/agent-lanes/places): what the 척척 writer looked up, kept for the next visit. One JSON file each."""
import contextlib
import hashlib
import json
import re
import time

import lanes

PLACES = lanes.LANES_DIR / "places"
FILE = "가게노트.md"
MAX_SHOWN = 200


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").replace("\0", "").split())[:limit]


def clean(raw) -> dict | None:
    """The writer's notes, checked. Every fact needs a source; without a name or facts there is nothing to keep."""
    if not isinstance(raw, dict) or not _text(raw.get("name"), 100):
        return None
    listed = lambda key: raw[key] if isinstance(raw.get(key), list) else []
    facts = [{"fact": _text(f.get("fact"), 300), "source": _text(f.get("source"), 300)} for f in listed("facts")[:30] if isinstance(f, dict)]
    facts = [f for f in facts if f["fact"] and f["source"]]
    if not facts:
        return None
    return {"name": _text(raw["name"], 100), "address": _text(raw.get("address"), 200), "facts": facts,
            "keywords": [k for k in (_text(k, 40) for k in listed("keywords")[:20]) if k]}


def save(notes: dict) -> None:
    """Replaces the notes of the same name: the writer was shown the old ones and carries over what still holds."""
    PLACES.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(re.sub(r"\W", "", notes["name"]).lower().encode()).hexdigest()[:16]
    path = PLACES / f"{key}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(notes | {"checked": time.strftime("%Y-%m-%d")}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def as_text() -> str:
    notes = []
    for path in PLACES.glob("*.json"):
        with contextlib.suppress(ValueError, OSError):
            notes.append(json.loads(path.read_text(encoding="utf-8")))
    notes.sort(key=lambda n: n["checked"], reverse=True)
    return "\n\n".join(f"## {n['name']}\n- 확인한 날: {n['checked']}\n- 주소: {n['address'] or '모름'}\n- 키워드: {', '.join(n['keywords'])}\n" +
                       "\n".join(f"- {f['fact']} ({f['source']})" for f in n["facts"]) for n in notes[:MAX_SHOWN]) or "(아직 없음)"
