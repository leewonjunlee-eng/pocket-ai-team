import asyncio
import io

import pytest
from PIL import Image

import claude_chat as chat
import claude_photos as photos
from test_claude_queue import FakeClaude, events, web  # noqa: F401 (fixture)


def picture(size=(40, 20), kind="JPEG", **save):
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, kind, **save)
    return out.getvalue()


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "FOLDER", tmp_path)
    monkeypatch.setattr(photos, "MARK_RE", photos.re.compile(r"\s*\[첨부 사진: " + photos.re.escape(str(tmp_path)) + rf"/({photos.NAME})\]"))
    return tmp_path


def upload(web, data):
    return web.post("/api/claude/photos", content=data)


def test_photos_reach_claude_as_files(web, folder):
    names = [upload(web, picture()).json()["name"] for _ in range(12)]  # more than the old limit of 6
    assert web.post(web.url + "/queue", json={"message": "이거 봐", "photos": names}).status_code == 201
    assert web.post(web.url + "/queue", json={"photos": names[:1]}).status_code == 201  # no text
    web.post("/finish")
    assert events(web).count("user.message") == 2
    assert FakeClaude.asked[1].startswith("이거 봐") and all(str(folder / n) in FakeClaude.asked[1] for n in names)
    shown = photos.content(FakeClaude.asked[1])
    assert shown[0] == {"type": "text", "text": "이거 봐"} and len(shown) == 13
    assert photos.title(FakeClaude.asked[1]) == "이거 봐" and photos.title(FakeClaude.asked[2]) == "사진"
    assert web.get(shown[1]["image_url"]["url"]).headers["content-type"] == "image/webp"


def test_original_is_kept_but_a_sideways_photo_is_turned(folder):
    data = picture(kind="PNG")
    assert (folder / photos.save(data)).read_bytes() == data
    exif = Image.Exif()
    exif[0x0112] = 6
    with Image.open(folder / photos.save(picture((40, 20), exif=exif))) as turned:
        assert turned.size == (20, 40)


def test_bad_uploads_and_names_are_refused(web, folder):
    assert upload(web, b"not a photo").status_code == 400
    for bad in (["../../etc/passwd"], ["0" * 32 + ".jpg"], "x", [1]):
        assert web.post(web.url + "/queue", json={"message": "x", "photos": bad}).status_code == 400
    assert web.post(web.url + "/queue", json={"message": " ", "photos": []}).status_code == 400
    assert web.get("/api/claude/photos/passwd").status_code == 404


def test_only_reading_uploaded_photos_skips_approval(folder):
    assert photos.readable("Read", {"file_path": str(folder / "a.jpg")})
    assert not photos.readable("Read", {"file_path": str(folder / "../secret")})
    assert not photos.readable("Write", {"file_path": str(folder / "a.jpg")})
    (folder / "link.jpg").symlink_to("/etc/passwd")
    assert not photos.readable("Read", {"file_path": str(folder / "link.jpg")})
