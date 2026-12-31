"""척척: ready-made jobs. The user picks one, adds photos and a few words, and gets a draft to post.

FLOWS describes each job; the web page draws its form from `fields`. To add one: an entry here, its prompt in flows/,
and its checks in read_posts. Nothing is published from here: the user reviews the draft and posts it.
Shared by works_web.py (create, answer, retry) and runner.py (advance). One folder per job:
~/agent-lanes/jobs/<id>/job.json + photos/01.jpg...
"""
import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import blog
import cards
import lanes
import photo_edit
import places

log = logging.getLogger("works")
JOBS = lanes.LANES_DIR / "jobs"
PROMPTS = Path(__file__).parent / "flows"
ID_RE = re.compile(r"w_[0-9a-f]{12}")
WRITER = "claude"
MAX_PHOTO_BYTES = 6_000_000
MAX_TEXT_CHARS = 3000
DRAFT_SECONDS = 24 * 3600
MAX_POSTS = 6  # restaurants in one upload
SHEET_PHOTOS = 9
DISCLOSURE = "이 글은 가게에서 식사를 제공받아 썼습니다."
COVER = ("kicker", "title", "sub")
ACTIVE = ("queued", "writing")

CHANNELS = {
    "naver": {"label": "네이버 블로그", "photos": 30},
    "instagram": {"label": "인스타그램", "photos": 10},
}
FLOWS = {
    "food": {
        "title": "맛집 포스팅", "icon": "🍽️",
        "description": "음식 사진을 잔뜩 올리면 가게별로 나눠 네이버 블로그와 인스타그램 초안을 써요.",
        "photos": {"min": 1, "max": 60}, "channels": ["naver", "instagram"], "prompt": "food_post.md",
        "fields": [
            {"name": "place", "type": "text", "label": "가게 이름 (선택)", "hint": "비워 두면 사진에서 찾아요. 여러 곳이면 비워 두세요."},
            {"name": "memo", "type": "textarea", "label": "한마디 (선택)", "hint": "뭐가 맛있었는지, 가격, 분위기. 적은 만큼만 글에 들어가요."},
            {"name": "sponsored", "type": "check", "label": "협찬이나 초대로 먹었어요 (글에 표시돼요)"},
        ],
    },
}


class WorkError(lanes.LaneError):
    """Message is safe to show to the user."""


# --- storage -------------------------------------------------------------------------------------

def folder(job_id: str) -> Path:
    if not ID_RE.fullmatch(job_id) or not (JOBS / job_id / "job.json").exists():
        raise WorkError("없는 업무입니다")
    return JOBS / job_id


def load(job_id: str) -> dict:
    return json.loads((folder(job_id) / "job.json").read_text(encoding="utf-8"))


def _save(job: dict) -> None:
    path = JOBS / job["id"] / "job.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


@contextlib.contextmanager
def editing(job_id: str):
    """The job, locked against the other process; saved when the block ends without an error."""
    with (folder(job_id) / "lock").open("w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        job = load(job_id)
        yield job
        _save(job)


def recent(flow: str | None = None, limit: int | None = 20) -> list[dict]:
    jobs = []
    for path in JOBS.glob("w_*/job.json"):
        with contextlib.suppress(ValueError, OSError):
            jobs.append(json.loads(path.read_text(encoding="utf-8")))
    jobs = [j for j in jobs if j["state"] != "draft" and flow in (None, j["flow"])]
    jobs.sort(key=lambda j: -j["created"])
    return [j for n, j in enumerate(jobs) if limit is None or n < limit or j["state"] not in ("done", "stopped")]


# --- what the user does --------------------------------------------------------------------------

def create(flow: str, fields: dict, channels: list, photos: int) -> dict:
    if flow not in FLOWS:
        raise WorkError("없는 업무입니다")
    spec, clean = FLOWS[flow], {}
    for field in spec["fields"]:
        value = fields.get(field["name"])
        clean[field["name"]] = value is True if field["type"] == "check" else \
            (value if isinstance(value, str) else "").replace("\0", "").strip()[:MAX_TEXT_CHARS]
    chosen = [c for c in spec["channels"] if c in channels]
    if not chosen:
        raise WorkError("글을 쓸 곳을 하나 이상 고르세요")
    limits = spec["photos"]
    if type(photos) is not int or not limits["min"] <= photos <= limits["max"]:
        raise WorkError(f"사진은 {limits['min']}~{limits['max']}장까지입니다")
    job = {"id": f"w_{secrets.token_hex(6)}", "flow": flow, "created": time.time(), "state": "draft", "fields": clean,
           "channels": chosen, "photos": photos, "answers": [], "steps": {}, "post": None, "message": ""}
    (JOBS / job["id"] / "photos").mkdir(parents=True)
    _save(job)
    return job


def add_photo(job_id: str, number: int, data: bytes) -> None:
    """The browser always sends JPEG made from pixels, so no location or other hidden data comes along."""
    if len(data) > MAX_PHOTO_BYTES or not data.startswith(b"\xff\xd8\xff"):
        raise WorkError("사진을 읽지 못했습니다 (JPEG, 6MB 이하)")
    with editing(job_id) as job:  # locked, so a late upload cannot change a job that has started
        if job["state"] != "draft" or not 1 <= number <= job["photos"]:
            raise WorkError("사진을 받을 수 없습니다")
        (folder(job_id) / "photos" / f"{number:02d}.jpg").write_bytes(data)


def start(job_id: str) -> None:
    with editing(job_id) as job:
        if job["state"] != "draft":
            raise WorkError("이미 시작했습니다")
        missing = [n for n in range(1, job["photos"] + 1) if not (folder(job_id) / "photos" / f"{n:02d}.jpg").exists()]
        if missing:
            raise WorkError(f"사진 {len(missing)}장이 덜 올라왔습니다. 다시 눌러 주세요")
        job["state"] = "queued"


def answer(job_id: str, text: str) -> None:
    """An answer to the writer's question, or what to change in the draft: write again."""
    text = text.replace("\0", "").strip()[:MAX_TEXT_CHARS]
    if not text:
        raise WorkError("내용을 적어 주세요")
    with editing(job_id) as job:
        if job["state"] not in ("question", "review"):
            raise WorkError("지금은 답할 것이 없습니다")
        asked = job["message"] if job["state"] == "question" else "초안을 보고 고쳐 달라고 한 것"
        job["answers"].append({"asked": asked, "answer": text})
        job.update(state="queued", message="")


def finish(job_id: str) -> None:
    """The user has taken the draft."""
    with editing(job_id) as job:
        if job["state"] != "review":
            raise WorkError("확인할 초안이 없습니다")
        job["state"] = "done"


def retry(job_id: str) -> None:
    """Write again, or go back to the draft if there is one."""
    with editing(job_id) as job:
        if job["state"] not in ("attention", "stopped"):
            raise WorkError("다시 시도할 것이 없습니다")
        job["post"] = job["post"] or job.get("previous")
        job.update(state="review" if job["post"] else "queued", message="", previous=None)


def stop(job_id: str) -> None:
    with editing(job_id) as job:
        if job["state"] not in (*ACTIVE, "question", "review"):
            raise WorkError("이미 끝났습니다")
        for step in job["steps"].values():
            if step.get("card") and (card := card_of(step)) and card["status"] in ("ready", "running"):
                lanes.block(step["card"], "사용자가 척척에서 중지했습니다")  # if this fails the job is not shown as stopped
        job.update(state="stopped", message="중지했어요.")


# --- what the runner does ------------------------------------------------------------------------

def card_of(step: dict) -> dict | None:
    rows = lanes.query("SELECT id, status, result, (SELECT COALESCE(NULLIF(error, ''), summary) FROM task_runs WHERE "
                       "task_id = tasks.id ORDER BY id DESC LIMIT 1) AS note FROM tasks WHERE id = ?", (step["card"],))
    return rows[0] if rows else None


def new_card(job: dict, name: str, agent: str, title: str, body: str) -> None:
    step = job["steps"].setdefault(name, {})
    step["attempt"] = step.get("attempt", 0) + 1
    # The key makes a crash between creating the card and saving its id harmless: the same card comes back.
    out = lanes.kanban("create", "--body-file", "-", "--assignee", agent, "--created-by", "works", "--idempotency-key",
                       f"{job['id']}-{name}-{step['attempt']}", "--json", "--", title, stdin=body)
    step.update(card=json.loads(out)["id"], error="", since=time.time())


def step_for(task_id: str) -> tuple[dict, str] | None:
    """(job, step name) this card belongs to. Read from the job's own file: text on a card cannot claim it."""
    for job in recent(limit=None):
        for name, step in job["steps"].items():
            if step.get("card") == task_id:
                return job, name
    return None


def prepare(task_id: str, work: Path) -> str:
    """Put the job's photos into the card's folder. Returns "write", or "" if the card is not one of ours."""
    if not (found := step_for(task_id)):
        return ""
    job, name = found
    target = work / "photos"
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir()
    for n in range(1, job["photos"] + 1):
        shutil.copy(picture(job["id"], n), target / f"{n:02d}.jpg")
    contact_sheets(target, work / "sheets", job["photos"])
    shutil.rmtree(work / "edited", ignore_errors=True)
    if (done := folder(job["id"]) / "edited").is_dir():  # a rewrite goes on from the photos already edited
        shutil.copytree(done, work / "edited")
    (work / places.FILE).write_text(places.as_text(), encoding="utf-8")
    (work / "post.json").unlink(missing_ok=True)
    return name


def picture(job_id: str, number: int, channel: str = "") -> Path:
    """The photo as this channel gets it: framed, else edited, else as uploaded. Without a channel: as uploaded."""
    name = f"{number:02d}.jpg"
    kinds = {"": (), "instagram": ("instagram", "edited"), "naver": ("naver", "edited")}.get(channel, ("edited",))
    return next((p for kind in kinds if (p := folder(job_id) / kind / name).is_file()), folder(job_id) / "photos" / name)


def collect_edits(job: dict) -> None:
    """Plain files only: a link left in the work folder must not turn some other file into a photo."""
    source, target = _write_dir(job) / "edited", folder(job["id"]) / "edited"
    fresh = target.with_name("edited.new")
    shutil.rmtree(fresh, ignore_errors=True)
    if source.is_dir() and not source.is_symlink():
        fresh.mkdir()
        for path in source.iterdir():
            if path.is_file() and not path.is_symlink():
                shutil.copy(path, fresh / path.name)
    shutil.rmtree(target, ignore_errors=True)
    if fresh.is_dir():
        fresh.replace(target)


def dress(job_id: str, post: dict) -> None:
    """Instagram: 4:5, a headline on the first photo, names on the dishes. Naver: a headline on the first photo."""
    for channel in ("naver", "instagram"):
        target, draft = folder(job_id) / channel, post.get(channel, {})
        shutil.rmtree(target, ignore_errors=True)
        labels = {l["photo"]: {k: v for k, v in l.items() if k != "photo"} for l in draft.get("labels", [])}
        for i, n in enumerate(draft.get("photos", [])):
            source, out = picture(job_id, n, "edited"), target / f"{n:02d}.jpg"
            title = draft.get("cover") if i == 0 else None
            try:
                if title:
                    cards.cover(source, out, **title)
                elif n in labels:
                    cards.dish(source, out, **labels[n])
                elif channel == "instagram":
                    photo_edit.frame(source, out)
            except photo_edit.PhotoError as exc:  # the plain photo is fine too
                log.warning("%s: photo %d without words: %s", job_id, n, exc)
                out.unlink(missing_ok=True)


def contact_sheets(photos: Path, target: Path, count: int) -> None:
    """Numbered overviews, nine photos each: the writer sees dozens of photos without opening every one."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir()
    for first in range(1, count + 1, SHEET_PHOTOS):
        numbers = range(first, min(first + SHEET_PHOTOS, count + 1))
        cells = "".join(f"[{i}]scale=500:500:force_original_aspect_ratio=decrease,pad=500:500:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
                        f"drawtext=text='{n}':x=12:y=10:fontsize=54:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=8[c{i}];"
                        for i, n in enumerate(numbers))
        graph = cells + "".join(f"[c{i}]" for i in range(len(numbers))) + f"concat=n={len(numbers)}:v=1,tile=3x3"
        inputs = [arg for n in numbers for arg in ("-i", str(photos / f"{n:02d}.jpg"))]
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-frames:v", "1", "-q:v", "4",
                               str(target / f"{numbers[0]:02d}-{numbers[-1]:02d}.jpg")], capture_output=True, text=True, timeout=180)
        if done.returncode:
            raise WorkError(f"사진 모아보기를 만들지 못했습니다: {done.stderr[-200:]}")


def _write_dir(job: dict) -> Path:
    return lanes.WORK_DIR / job["steps"]["write"]["card"] / WRITER


def _edits(job: dict, masked: set[int]) -> dict[int, dict]:
    """What was done to each photo. A photo that needed covering but was not covered stops the whole draft."""
    done = _write_dir(job) / "edited"
    edits = {int(n): change for n, change in photo_edit.read_log(done).items() if (done / f"{int(n):02d}.jpg").is_file()}
    if missing := sorted(n for n in masked if not edits.get(n, {}).get("cover")):
        raise WorkError(f"가려야 할 곳을 가리지 못한 사진이 있습니다: {', '.join(map(str, missing))}번")
    return edits


def read_posts(job: dict) -> dict:
    """The writer's post.json, checked before the user sees it. {"question"} or {"posts": [...]}"""
    path = _write_dir(job) / "post.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        json.dumps(data, ensure_ascii=False).encode()  # a broken character would fail later, on every save
        if data.get("question"):
            return {"question": str(data["question"])[:1000]}
        excluded = [{"photo": int(e["photo"]), "reason": str(e["reason"])[:200]} for e in data.get("excluded") or []]
        usable = set(range(1, job["photos"] + 1)) - {e["photo"] for e in excluded}
        posts = [_checked(post, job["channels"], usable, job["fields"].get("sponsored")) | {"excluded": excluded} for post in data["posts"][:MAX_POSTS]]
        before = job.get("previous") or {}  # a rewrite: same restaurant, and what was covered stays covered
        if before and len(posts) != 1:
            raise WorkError("고쳐 쓴 글이 한 편이 아닙니다")
        used = {n for post in posts for c in job["channels"] for n in post[c]["photos"]}
        edits = _edits(job, ({int(n) for n in data.get("masked") or []} | set(before.get("masked", []))) & used)
        for post in posts:
            mine = {n for c in job["channels"] for n in post[c]["photos"]} & set(edits)
            post["edited"] = sorted(mine)
            post["masked"] = sorted(n for n in mine if edits[n].get("cover"))
        if not posts:
            raise WorkError("쓴 글이 없습니다")
        return {"question": None, "posts": posts}
    except photo_edit.PhotoError as exc:
        raise WorkError(str(exc)) from exc
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise WorkError(f"원고 파일을 읽지 못했습니다 ({type(exc).__name__})") from exc


def _disclosed(text: str, sponsored: bool) -> str:
    """A sponsored post says so in its first lines, whatever the writer did."""
    return f"{DISCLOSURE}\n\n{text}" if sponsored and not text.strip().startswith(DISCLOSURE) else text


def _checked(post: dict, channels: list[str], usable: set[int], sponsored: bool = False) -> dict:
    out = {"place": str(post.get("place") or "")[:200], "sources": [str(s) for s in post.get("sources") or []][:20],
           "notes": places.clean(post.get("notes")), "map": _place(post.get("map"))}
    if "naver" in channels:
        naver = post["naver"]
        # Every mark on a line of its own, whatever the writer did: the rest of the code relies on it.
        body = blog.layout(blog.PHOTO_RE.sub(lambda m: f"\n\n{m[0]}\n\n", _disclosed(str(naver["body"]), sponsored).replace("**", "")))
        photos = [int(m[1]) for m in blog.PHOTO_RE.finditer(body)]
        if not str(naver["title"]).strip() or not photos or not set(photos) <= usable or len(set(photos)) != len(photos) \
                or len(photos) > CHANNELS["naver"]["photos"]:
            raise WorkError("네이버 원고가 비었거나 사진 번호가 맞지 않습니다")
        out["naver"] = {"title": " ".join(str(naver["title"]).split())[:100], "body": body, "photos": photos,
                        "tags": [str(t).lstrip("#").replace(" ", "") for t in naver.get("tags") or []][:30],
                        "cover": cards.clean(naver.get("cover"), COVER)}
    if "instagram" in channels:
        insta = post["instagram"]
        if not isinstance(insta["photos"], list):
            raise WorkError("인스타 사진 목록을 읽지 못했습니다")
        photos = list(dict.fromkeys(int(n) for n in insta["photos"]))[:CHANNELS["instagram"]["photos"]]
        if not str(insta["caption"]).strip() or not photos or not set(photos) <= usable:
            raise WorkError("인스타 원고가 비었거나 사진 번호가 맞지 않습니다")
        out["instagram"] = {"caption": blog.layout(_disclosed(str(insta["caption"]), sponsored).replace("**", ""), 20)[:2200], "photos": photos,
                            "cover": cards.clean(insta.get("cover"), COVER),
                            "labels": [words | {"photo": int(l["photo"])} for l in insta.get("labels") or []
                                       if int(l["photo"]) in photos and (words := cards.clean(l, ("name", "note")))]}
    return out


def _place(raw) -> dict | None:
    """Name and address to look up when the user adds the map."""
    if not isinstance(raw, dict):
        return None
    name, address = (" ".join(re.sub(r"[^ -~가-힣]|[`'\"]", " ", str(raw.get(k) or "")).split())[:80] for k in ("name", "address"))
    return {"name": name, "address": address} if name and address else None


def split(job: dict, posts: list[dict]) -> None:
    """One job per restaurant: this one keeps the first post, each other post gets a job of its own."""
    for n, post in enumerate(posts[1:], start=2):
        # The same id every time, so a crash halfway cannot make a second copy.
        twin = f"w_{hashlib.sha256('-'.join((job['id'], job['steps']['write']['card'], str(n))).encode()).hexdigest()[:12]}"
        if (JOBS / twin / "job.json").exists() and load(twin)["state"] != "draft":
            continue
        for kind in ("photos", "edited"):
            if (source := folder(job["id"]) / kind).is_dir():
                shutil.rmtree(JOBS / twin / kind, ignore_errors=True)
                shutil.copytree(source, JOBS / twin / kind, copy_function=os.link)
        # Saved stopped first: framing needs the job to exist, and nothing may be shown before it is done.
        _save(job | {"id": twin, "state": "draft", "steps": {}, "post": None})
        dress(twin, post)
        _save(job | {"id": twin, "steps": {"write": job["steps"]["write"]}, "post": post, "previous": None, "state": "review", "created": job["created"] - n / 1000})
    dress(job["id"], posts[0])
    job.update(post=posts[0], previous=None, state="review", message="")


def write_card(job: dict) -> None:
    spec, fields = FLOWS[job["flow"]], job["fields"]
    answers = "\n".join(f"- {a['asked']} → {a['answer']}" for a in job["answers"])
    old = job["post"] or job.get("previous")  # kept until the new draft is accepted, so a failed rewrite loses nothing
    if old:
        answers += f"\n- 이번에는 아래 지난 초안의 가게({old['place']}) 글 하나만 고친다. 다른 가게 사진은 무시하고 `posts`에 하나만 넣는다."
        answers += "\n- 지난 초안(고칠 점만 고친다): " + json.dumps(old, ensure_ascii=False)
    body = (PROMPTS / spec["prompt"]).read_text(encoding="utf-8").format(
        photo_count=job["photos"], place=fields.get("place") or "(적지 않음)", memo=fields.get("memo") or "(없음)",
        sponsored="협찬·초대 방문" if fields.get("sponsored") else "표시 없음 (협찬이라고 쓰지도, 내돈내산이라고 쓰지도 않는다)",
        channels=", ".join(CHANNELS[c]["label"] for c in job["channels"]),
        max_posts=MAX_POSTS, naver_photos=CHANNELS["naver"]["photos"], instagram_photos=CHANNELS["instagram"]["photos"],
        answers=answers and f"- 사용자의 추가 답변\n{answers}")
    job.update(previous=old, post=None)
    new_card(job, "write", WRITER, f"척척 · {spec['title']} 원고 · {fields.get('place') or '사진 ' + str(job['photos']) + '장'}"[:150], body)


def _advance(job: dict) -> None:
    if job["state"] == "queued":
        write_card(job)
        job["state"] = "writing"
    elif job["state"] == "writing":
        card = card_of(job["steps"]["write"])
        if not card or card["status"] in ("blocked", "archived"):
            raise WorkError((card and card["note"]) or "글쓰기가 멈췄습니다")
        if card["status"] == "done":
            written = read_posts(job)
            if written["question"]:
                job.update(state="question", message=written["question"])
            else:
                collect_edits(job)
                split(job, written["posts"])
                for post in written["posts"]:
                    if post["notes"]:
                        places.save(post["notes"])


def advance(tell=lambda job, text: None) -> None:
    """One pass over the running jobs. `tell(job, text)`: a message for the user, on every stop that needs or informs them."""
    for path in JOBS.glob("w_*/job.json"):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if job["state"] == "draft" and time.time() - job["created"] > DRAFT_SECONDS:
            shutil.rmtree(path.parent, ignore_errors=True)
        if job["state"] not in ACTIVE:
            continue
        with editing(job["id"]) as job:
            if job["state"] not in ACTIVE:
                continue
            before = job["state"]
            try:
                _advance(job)
            except lanes.LaneError as exc:
                log.warning("%s: %s", job["id"], exc)
                job.update(state="attention", message=str(exc)[:600])
            except Exception as exc:  # a bug in one job must not stop the runner
                log.exception("%s", job["id"])
                job.update(state="attention", message=f"내부 오류: {type(exc).__name__}")
            if job["state"] != before:
                log.info("%s: %s -> %s", job["id"], before, job["state"])
            if job["state"] not in ACTIVE:
                tell(job, summary(job))


def summary(job: dict) -> str:
    title = f"{FLOWS[job['flow']]['icon']} {FLOWS[job['flow']]['title']} · {(job['post'] or {}).get('place') or job['fields'].get('place') or ''}".rstrip(" ·")
    head = {"review": "초안이 준비됐어요. 척척에서 확인해 주세요", "question": "물어볼 게 있어요", "attention": "확인이 필요해요"}[job["state"]]
    return "\n".join(filter(None, (title, head, job["message"])))
