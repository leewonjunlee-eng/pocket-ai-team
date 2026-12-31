import subprocess

import pytest

import photo_edit


@pytest.fixture
def picture(tmp_path):
    def make(size="800x600", source="testsrc2"):
        path = tmp_path / f"{size}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"{source}=s={size}", "-frames:v", "1", str(path)], check=True)
        return path
    return make


def pixels(path, area):
    x, y, w, h = area
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"crop={w}:{h}:{x}:{y},format=gray", "-f", "rawvideo", "-"],
                          capture_output=True, check=True).stdout


def roughness(data):
    return sum(abs(a - b) for a, b in zip(data, data[1:])) / len(data)


def test_cover_removes_detail_only_there(picture, tmp_path):
    source, out = picture(source="nullsrc,geq=lum='random(1)*255':cb=128:cr=128,scale"), tmp_path / "e" / "01.jpg"
    photo_edit.render(source, out, cover=[[50, 50, 20, 20], [95, 95, 10, 10]])
    inside, outside = (400, 300, 160, 120), (0, 0, 300, 200)
    assert roughness(pixels(out, inside)) < roughness(pixels(source, inside)) / 3
    assert abs(roughness(pixels(out, outside)) - roughness(pixels(source, outside))) < 2


def test_light_rotate_crop(picture, tmp_path):
    source, out = picture(source="smptebars"), tmp_path / "e" / "01.jpg"
    photo_edit.render(source, out, brightness=10, warmth=-10, rotate=3, crop=[10, 10, 80, 80])
    width, height = photo_edit.size(out)
    assert 500 < width < 640 and 380 < height < 480
    photo_edit.render(source, out, brightness=10)
    assert sum(pixels(out, (0, 0, 800, 600))) > sum(pixels(source, (0, 0, 800, 600)))


@pytest.mark.parametrize("bad", [{"brightness": 90}, {"rotate": 45}, {"crop": [0, 0, 20, 20]}, {"cover": [[0, 0, 0, 5]]},
                                 {"cover": [[float("nan"), 0, 5, 5]]}, {"brightness": float("nan")}])
def test_too_much_is_refused(picture, tmp_path, bad):
    with pytest.raises(photo_edit.PhotoError):
        photo_edit.render(picture(), tmp_path / "x.jpg", **bad)


@pytest.mark.parametrize("size", ["600x800", "800x600", "450x800", "801x601"])
def test_instagram_is_always_four_by_five(picture, tmp_path, size):
    photo_edit.frame(picture(size), tmp_path / "i" / "01.jpg")
    assert photo_edit.size(tmp_path / "i" / "01.jpg") == photo_edit.INSTAGRAM


def test_cards_have_instagram_size_and_leave_the_food_alone(picture, tmp_path):
    import cards
    source, plain, card = picture("720x960"), tmp_path / "e" / "p.jpg", tmp_path / "e" / "c.jpg"
    photo_edit.frame(source, plain)
    cards.cover(source, card, "고려대 맛집  /  우정초밥", "1인 10만원에\n13코스가 나왔다", "안키모 · 금태 솥밥")
    assert photo_edit.size(card) == photo_edit.INSTAGRAM
    top, words = (0, 0, 1080, 300), (0, 700, 1080, 500)
    change = lambda area: sum(abs(a - b) for a, b in zip(pixels(plain, area), pixels(card, area))) / (area[2] * area[3])
    assert change(top) < 4 < 30 < change(words)
    with pytest.raises(photo_edit.PhotoError):
        cards.dish(source, card, "이름", "띄어쓰기없이" * 20)
