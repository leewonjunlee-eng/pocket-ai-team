import json

import pytest

import blog
import lanes
import works

BODY = "첫 문장이에요. 이 문장은 폰 화면 한 줄에 다 들어가지 않을 만큼 조금 길게 적어 둔 문장이에요.\n[사진 2: 간판] \n## 소제목\n다음 문단이에요.\n[사진 1: 접시]"
POST = {"place": "가게", "naver": {"title": "제목이에요", "body": BODY, "tags": ["#맛집"]}, "instagram": {"caption": "캡션이에요.", "photos": [1, 2]}}


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = type("World", (), {})()
    w.cards, w.told = {}, []
    monkeypatch.setattr(works, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(lanes, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(works.places, "PLACES", tmp_path / "places")
    monkeypatch.setattr(works.photo_edit, "frame", lambda source, target: (target.parent.mkdir(exist_ok=True), target.write_bytes(source.read_bytes() + b"4:5")))
    monkeypatch.setattr(lanes, "load_agents", lambda: {"claude": {"kind": "claude"}})

    def kanban(*args, stdin=None):
        key = args[args.index("--idempotency-key") + 1]
        card = w.cards.setdefault(key, {"id": f"t_{len(w.cards):04x}", "status": "ready", "result": None, "note": None, "title": args[-1], "body": stdin})
        return json.dumps({"id": card["id"]})
    monkeypatch.setattr(lanes, "kanban", kanban)
    monkeypatch.setattr(works, "card_of", lambda step: next(c for c in w.cards.values() if c["id"] == step["card"]))

    def new(photos=2, channels=("naver", "instagram")):
        job = works.create("food", {"memo": "맛있었어 {중괄호}"}, list(channels), photos)
        for n in range(1, photos + 1):
            works.add_photo(job["id"], n, b"\xff\xd8\xff" + bytes([n]))
        works.start(job["id"])
        return job["id"]
    w.new, w.step = new, lambda: works.advance(lambda job, text: w.told.append(text))

    def finish(match, result="", **files):
        card = next(c for c in reversed(w.cards.values()) if match in c["title"] and c["status"] == "ready")
        for name, content in files.items():
            folder = lanes.WORK_DIR / card["id"] / "claude"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{name}.json").write_text(json.dumps(content))
        card.update(status="done", result=result)
        return card
    w.finish = finish
    return w


def test_layout_never_cuts_words_or_leaves_scraps():
    lines = [l for l in blog.layout(BODY).split("\n") if l and not l.startswith("[")]
    assert all(blog.width(l) <= blog.LINE_WIDTH + 1 for l in lines)
    assert "".join(lines).replace(" ", "") == "".join(l for l in BODY.split("\n") if not l.startswith("[")).replace(" ", "")
    assert blog.wrap("코스는 라디치오와 단감, 한우 채끝, 디저트로 구성됐어요.")[-1] != "구성됐어요."


def test_draft_is_reviewed_rewritten_and_taken(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST]})
    world.step()
    assert works.load(job)["state"] == "review" and "초안" in world.told[0]
    works.answer(job, "제목을 짧게")
    world.step()
    assert "제목을 짧게" in list(world.cards.values())[-1]["body"]
    with pytest.raises(works.WorkError):
        works.finish(job)
    world.finish("원고", post={"posts": [POST]})
    world.step()
    works.finish(job)
    world.step()
    assert works.load(job)["state"] == "done" and len(world.cards) == 2


def test_a_stopped_draft_comes_back(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST]})
    world.step()
    works.stop(job)
    works.retry(job)
    assert works.load(job)["state"] == "review"


def test_each_restaurant_gets_its_own_job(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST, POST | {"place": "둘째"}], "excluded": []})
    world.step()
    places = sorted(j["post"]["place"] for j in works.recent())
    assert places == ["가게", "둘째"] and len({j["id"] for j in works.recent()}) == 2
    assert all((works.folder(j["id"]) / "photos/02.jpg").exists() for j in works.recent())


@pytest.mark.parametrize("bad", [
    {"posts": []}, {"posts": [POST | {"naver": POST["naver"] | {"body": "사진 없음"}}]},
    {"posts": [POST], "excluded": [{"photo": 1, "reason": "얼굴"}]}, {"posts": [POST | {"instagram": {"caption": "x", "photos": [9]}}]}])
def test_a_wrong_draft_is_never_shown(world, bad):
    job = world.new()
    world.step()
    world.finish("원고", post=bad)
    world.step()
    assert works.load(job)["state"] == "attention" and len(world.cards) == 1


def test_words_go_on_photos(world, monkeypatch):
    drawn = []
    monkeypatch.setattr(works.cards, "cover", lambda source, target, **w: (drawn.append(("cover", w["title"])), target.parent.mkdir(exist_ok=True), target.write_bytes(b"cover")))
    monkeypatch.setattr(works.cards, "dish", lambda source, target, **w: (drawn.append(("dish", w["name"])), target.write_bytes(b"dish")))
    cover = {"cover": {"kicker": "동네", "title": "10만원에\n13코스"}}
    post = POST | {"map": {"name": "가게`", "address": "서울 종암로5길 29"}, "naver": POST["naver"] | cover,
                   "instagram": POST["instagram"] | cover | {"labels": [{"photo": 2, "name": "안키모", "note": "아귀 간"}, {"photo": 9, "name": "없는 사진"}]}}
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [post]})
    world.step()
    assert drawn == [("cover", "10만원에\n13코스")] * 2 + [("dish", "안키모")]
    assert works.picture(job, 2, "naver").read_bytes() == b"cover"  # the first photo of the blog text
    assert works.load(job)["post"]["map"]["name"] == "가게"


def test_words_too_long_for_a_card_stop_the_draft(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST | {"instagram": POST["instagram"] | {"cover": {"title": "가" * 40}}}]})
    world.step()
    assert works.load(job)["state"] == "attention" and "카드 글" in works.load(job)["message"]


def test_numbered_lists_stay_on_one_line():
    assert blog.layout("1. 성게 전복\n2. 안키모") == "1. 성게 전복\n2. 안키모"


def edited_by_writer(world, change):
    card = next(c for c in reversed(world.cards.values()) if "원고" in c["title"])
    folder = lanes.WORK_DIR / card["id"] / "claude" / "edited"
    folder.mkdir(parents=True)
    (folder / "01.jpg").write_bytes(b"covered")
    (folder / "edits.json").write_text(json.dumps({"1": change}))


def test_edited_photos_and_notes_are_used(world):
    job = world.new()
    world.step()
    edited_by_writer(world, {"cover": [[1, 2, 3, 4]]})
    notes = {"name": "가게 본점", "address": "서울", "facts": [{"fact": "월요일 휴무", "source": "https://a"}, {"fact": "출처 없음"}], "keywords": ["초밥"]}
    world.finish("원고", post={"posts": [POST | {"notes": notes}, POST | {"place": "둘째"}], "masked": [1]})
    world.step()
    for each in works.recent():
        assert works.picture(each["id"], 1, "naver").read_bytes() == b"covered"
        assert works.picture(each["id"], 1, "instagram").read_bytes() == b"covered4:5"
        assert works.picture(each["id"], 2, "naver") == works.picture(each["id"], 2)
        assert each["post"]["masked"] == [1]
    assert "월요일 휴무" in works.places.as_text() and "출처 없음" not in works.places.as_text()


@pytest.mark.parametrize("change", [None, {"brightness": 5}])
def test_a_photo_that_was_not_covered_is_never_shown(world, change):
    job = world.new()
    world.step()
    if change:
        edited_by_writer(world, change)
    world.finish("원고", post={"posts": [POST], "masked": [1]})
    world.step()
    assert works.load(job)["state"] == "attention" and len(world.cards) == 1


def test_a_failed_rewrite_keeps_the_old_draft(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST]})
    world.step()
    works.answer(job, "제목을 짧게")
    world.step()
    world.finish("원고", post={"posts": []})
    world.step()
    assert works.load(job)["state"] == "attention"
    works.retry(job)
    assert works.load(job)["state"] == "review" and works.load(job)["post"]["place"] == "가게"


def test_a_failed_stop_is_not_shown_as_stopped(world, monkeypatch):
    def broken(*_):
        raise lanes.LaneError("보드 응답 없음")
    job = world.new()
    world.step()
    monkeypatch.setattr(lanes, "block", broken)
    with pytest.raises(lanes.LaneError):
        works.stop(job)
    assert works.load(job)["state"] == "writing"


def test_an_old_job_is_still_found_by_its_card(world):
    job = world.new()
    world.step()
    card = works.load(job)["steps"]["write"]["card"]
    for _ in range(60):
        world.new(photos=1)
    assert works.step_for(card)[0]["id"] == job


def test_closing_quotes_stay_with_their_sentence():
    assert blog.layout("“맛있어요.” 다음 메뉴예요.").split("\n") == ["“맛있어요.”", "다음 메뉴예요."]


def test_a_sponsored_draft_always_says_so(world):
    job = works.create("food", {"sponsored": True}, ["naver", "instagram"], 2)["id"]
    for n in (1, 2):
        works.add_photo(job, n, b"\xff\xd8\xff" + bytes([n]))
    works.start(job)
    world.step()
    world.finish("원고", post={"posts": [POST | {"instagram": {"caption": "매일 제공받는 해산물이에요.", "photos": [1]}}]})
    world.step()
    post = works.load(job)["post"]
    for text in (post["naver"]["body"], post["instagram"]["caption"]):
        assert text.replace("\n", " ").startswith(works.DISCLOSURE)


def test_a_question_during_a_rewrite_keeps_the_old_draft(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST]})
    world.step()
    works.answer(job, "제목을 짧게")
    world.step()
    world.finish("원고", post={"question": "어느 지점인가요?"})
    world.step()
    works.answer(job, "본점")
    world.step()
    assert "지난 초안" in list(world.cards.values())[-1]["body"] and works.load(job)["previous"]["place"] == "가게"


def test_a_broken_character_stops_only_its_job(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"posts": [POST | {"place": "\ud800"}]})
    world.step()
    assert works.load(job)["state"] == "attention"


def test_links_are_not_taken_as_photos(world, tmp_path):
    job = world.new()
    world.step()
    secret = tmp_path / "secret"
    secret.write_text("비밀")
    folder = lanes.WORK_DIR / works.load(job)["steps"]["write"]["card"] / "claude" / "edited"
    folder.mkdir(parents=True)
    (folder / "01.jpg").symlink_to(secret)
    works.collect_edits(works.load(job))
    assert works.picture(job, 1, "naver") == works.picture(job, 1)


def test_waiting_jobs_never_leave_the_list(world):
    job = world.new()
    world.step()
    world.finish("원고", post={"question": "어디예요?"})
    world.step()
    for _ in range(25):
        works.stop(world.new(photos=1))
    assert job in [j["id"] for j in works.recent()] and len(works.recent()) == 21


@pytest.mark.parametrize("post", [{"posts": [POST]}, {"posts": [POST, POST | {"place": "둘째"}]}])
def test_a_rewrite_keeps_photos_covered_and_stays_one_post(world, post):
    job = world.new()
    world.step()
    edited_by_writer(world, {"cover": [[1, 2, 3, 4]]})
    world.finish("원고", post={"posts": [POST], "masked": [1]})
    world.step()
    works.answer(job, "색을 되돌려 줘")
    world.step()
    world.finish("원고", post=post)  # the new draft no longer covers photo 1, or brings another restaurant
    world.step()
    assert works.load(job)["state"] == "attention"
    works.retry(job)
    assert works.picture(job, 1, "naver").read_bytes() == b"covered"


def test_the_writer_and_the_check_use_the_same_disclosure():
    assert works.DISCLOSURE in __import__("pathlib").Path(works.__file__).with_name("flows").joinpath("food_post.md").read_text(encoding="utf-8")
    assert works._disclosed(works.DISCLOSURE + "\n본문", True).count(works.DISCLOSURE) == 1
