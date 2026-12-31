"""Words on photos: a cover with a headline, and dish photos with the dish's name and one line about it.

Same look every time, so the account is recognizable: gold small line, big white headline, on a soft dark fade.
"""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import photo_edit

FONTS = Path(__file__).parent / "fonts"  # Pretendard, SIL Open Font License
GOLD, WHITE, SOFT = (255, 214, 137), (255, 255, 255), (232, 232, 232)
SIDE = 72
EDGE = 150  # Naver and the Instagram profile grid crop the top and bottom of the cover: no words there
DRAWABLE = re.compile(r"[ -~가-힣ㄱ-ㅣ·…‘’“”–—×℃%]*")
LIMITS = {"kicker": 26, "title": 32, "sub": 40, "name": 20, "note": 56}


def clean(raw, keys: tuple[str, ...]) -> dict | None:
    """The writer's words for one card, or None without the first of `keys` that matters (title or name)."""
    if not isinstance(raw, dict):
        return None
    out = {}
    for key in keys:
        lines = [" ".join(l.split()) for l in str(raw.get(key) or "").replace("\\n", "\n").split("\n")]
        text = "\n".join(l for l in lines if l)
        if not DRAWABLE.fullmatch(text.replace("\n", "")) or len(text) > LIMITS[key]:
            raise photo_edit.PhotoError(f"카드 글({key})은 {LIMITS[key]}자까지, 한글·영문·숫자·기본 부호만 됩니다: {text[:60]}")
        out[key] = text
    out["at"] = "top" if raw.get("at") == "top" else "bottom"
    return out if out.get("title") or out.get("name") else None


def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Pretendard-{weight}.otf"), size)


def _wrap(text: str, font, width: int) -> list[str]:
    """Break at spaces into the fewest lines that fit, as even as possible: no single word left alone."""
    words, best = text.split(), None
    if font.getlength(text) <= width:
        return [text]
    for cut in range(1, len(words)):
        lines = [" ".join(words[:cut]), " ".join(words[cut:])]
        longest = max(map(font.getlength, lines))
        if longest <= width and (best is None or longest < best[0]):
            best = longest, lines
    if not best:
        raise photo_edit.PhotoError(f"글이 길어 두 줄에 들어가지 않습니다: {text}")
    return best[1]


def _fit(lines: list[str], weight: str, biggest: int, smallest: int, width: int):
    for size in range(biggest, smallest - 1, -4):
        font = _font(weight, size)
        if all(font.getlength(line) <= width for line in lines):
            return font
    raise photo_edit.PhotoError(f"제목이 깁니다. 짧게 줄이거나 두 줄로 나누세요: {' / '.join(lines)}")


def _draw(source: Path, target: Path, rows: list[tuple[str, ImageFont.FreeTypeFont, tuple, int]], at: str, edge: int) -> None:
    """rows: (text, font, colour, space above), top to bottom."""
    photo_edit.frame(source, target)  # 4:5 first
    picture = Image.open(target).convert("RGB")
    width, height = picture.size
    tall = sum(font.size * 1.18 + gap for _, font, _, gap in rows)
    reach = min(height, int(tall + edge + 260))  # how far the fade goes into the picture
    # Full strength behind the words, then gone.
    fade = Image.linear_gradient("L").resize((width, 260)).point(lambda v: int(v * .72))
    mask = Image.new("L", (width, height), 0)
    mask.paste(184, (0, height - reach + 260, width, height))
    mask.paste(fade, (0, height - reach))
    if at == "top":
        mask = mask.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    picture.paste((12, 10, 8), (0, 0), mask)
    draw = ImageDraw.Draw(picture)
    y = edge if at == "top" else height - edge - tall
    for text, font, colour, gap in rows:
        y += gap
        draw.text((SIDE, y), text, font=font, fill=colour)
        y += font.size * 1.18
    picture.save(target, quality=93, subsampling=0)


def cover(source: Path, target: Path, kicker: str = "", title: str = "", sub: str = "", at: str = "bottom") -> None:
    width = photo_edit.INSTAGRAM[0] - 2 * SIDE
    lines = title.split("\n")
    if len(lines) > 2:
        raise photo_edit.PhotoError("표지 제목은 두 줄까지입니다")
    big = _fit(lines, "ExtraBold", 136, 76, width)
    rows = [(kicker, _fit([kicker], "SemiBold", 44, 32, width), GOLD, 0)] if kicker else []
    rows += [(line, big, WHITE, 14 if i == 0 else 0) for i, line in enumerate(lines)]
    if sub:
        rows.append((sub, _fit([sub], "SemiBold", 44, 32, width), SOFT, 18))
    _draw(source, target, rows, at, EDGE)


def dish(source: Path, target: Path, name: str = "", note: str = "", at: str = "bottom") -> None:
    width = photo_edit.INSTAGRAM[0] - 2 * SIDE
    rows = [(name, _fit([name], "ExtraBold", 72, 48, width), WHITE, 0)]
    small = _font("SemiBold", 38)
    rows += [(line, small, SOFT, 12 if i == 0 else 0) for i, line in enumerate(_wrap(note, small, width) if note else [])]
    _draw(source, target, rows, at, 84)
