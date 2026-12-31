"""Photo touch-ups for the 척척 writer, with ffmpeg only: nothing is ever painted in or invented.

  python photo_edit.py mcp <work dir>     MCP server; runner.py starts it for a writing card

The writer edits, sees the result, and corrects it. Originals (photos/) stay as they are; results go to edited/.
"""
import json
import math
import subprocess
import sys
from pathlib import Path

VIEW_EDGE = 1400  # large enough to judge whether a covered name can still be read
MOSAIC = 5  # a covered area keeps at most this many samples along its longer side: letters cannot be recovered
MARGIN = .12  # cover a little more than asked
INSTAGRAM = (1080, 1350)
MAX_TRIM = .9  # crop to 4:5 only when at least this much of the picture stays; otherwise add a soft border
LOG = "edits.json"


class PhotoError(Exception):
    """Message is safe to show."""


def _ffmpeg(*args) -> bytes:
    try:
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise PhotoError("사진 처리가 너무 오래 걸립니다") from exc
    if done.returncode:
        raise PhotoError(f"사진을 처리하지 못했습니다: {done.stderr.decode(errors='replace')[-300:]}")
    return done.stdout


def size(path: Path) -> tuple[int, int]:
    done = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                           str(path)], capture_output=True, text=True, timeout=30)
    try:
        width, height = map(int, done.stdout.strip().split(",")[:2])
        return width, height
    except ValueError as exc:
        raise PhotoError("사진 크기를 읽지 못했습니다") from exc


def _box(box: list[float], width: int, height: int, margin: float = 0) -> tuple[int, int, int, int]:
    """[left, top, width, height] in percent -> pixels inside the picture."""
    if len(box) != 4 or not all(math.isfinite(v) for v in box) or box[2] <= 0 or box[3] <= 0 or not (0 <= box[0] < 100 and 0 <= box[1] < 100):
        raise PhotoError("영역은 [왼쪽, 위, 너비, 높이]를 0~100 퍼센트로 적습니다")
    x, y, w, h = box[0] / 100 * width, box[1] / 100 * height, box[2] / 100 * width, box[3] / 100 * height
    x0, y0 = max(0, int(x - w * margin)), max(0, int(y - h * margin))
    x1, y1 = min(width, math.ceil(x + w * (1 + margin))), min(height, math.ceil(y + h * (1 + margin)))
    return x0, y0, max(2, x1 - x0), max(2, y1 - y0)


def render(source: Path, target: Path, brightness: float = 0, warmth: float = 0, rotate: float = 0,
           crop: list[float] | None = None, cover: list[list[float]] | None = None) -> None:
    """Cover, straighten, crop, then light and colour. The limits keep the food looking like the food."""
    if not (abs(brightness) <= 20 and abs(warmth) <= 20 and abs(rotate) <= 8):
        raise PhotoError("밝기와 색온도는 -20~20, 기울기는 -8~8도까지입니다")
    width, height = size(source)
    chain, last = [], "0:v"
    for i, area in enumerate(cover or []):
        x, y, w, h = _box(area, width, height, MARGIN)
        x, y = min(x, width - w), min(y, height - h)
        few = max(w, h) / MOSAIC
        chain.append(f"[{last}]split[a{i}][b{i}];[b{i}]crop={w}:{h}:{x}:{y}:exact=1,"
                     f"scale={max(1, round(w / few))}:{max(1, round(h / few))}:flags=area,scale={w}:{h}:flags=bicubic[c{i}];"
                     f"[a{i}][c{i}]overlay={x}:{y}:format=rgb[o{i}]")
        last = f"o{i}"
    steps = []
    if rotate:
        angle = math.radians(rotate)
        keep = 1 / (math.cos(angle) + max(width / height, height / width) * abs(math.sin(angle)))  # no empty corners
        width_in, height_in = int(width * keep), int(height * keep)
        steps += [f"rotate={angle:.5f}", f"crop={width_in}:{height_in}"]
        width, height = width_in, height_in
    if crop:
        x, y, w, h = _box(crop, width, height)
        if w < width * .5 or h < height * .5:
            raise PhotoError("자르기는 가로와 세로 모두 절반 이상 남겨야 합니다")
        steps.append(f"crop={w}:{h}:{x}:{y}")
    if brightness:
        steps.append(f"eq=gamma={1 + brightness / 40:.3f}")  # gamma lifts the middle and does not wash out white plates
    if warmth:
        steps.append(f"colortemperature=temperature={6500 - warmth * 75:.0f}:pl=1")
    chain.append(f"[{last}]{','.join(steps) or 'null'}[out]")
    _save(target, "-i", source, "-filter_complex", ";".join(chain), "-map", "[out]")


def _save(target: Path, *args) -> None:
    target.parent.mkdir(exist_ok=True)
    tmp = target.with_suffix(".tmp.jpg")
    _ffmpeg(*args, "-frames:v", "1", "-map_metadata", "-1", "-pix_fmt", "yuvj420p", "-q:v", "2", tmp)
    tmp.replace(target)


def frame(source: Path, target: Path) -> None:
    """4:5 for Instagram. Trims a sliver, or puts the whole picture on a blurred copy of itself: no dish is cut off."""
    width, height = size(source)
    (w, h), ratio = INSTAGRAM, width / height
    fill = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    if min(ratio / (w / h), (w / h) / ratio) >= MAX_TRIM:
        graph = f"[0:v]{fill},setsar=1[out]"
    else:
        graph = (f"[0:v]split[a][b];[a]{fill},boxblur=40:2,eq=brightness=-0.06[back];"
                 f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[front];[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1[out]")
    _save(target, "-i", source, "-filter_complex", graph, "-map", "[out]")


def read_log(folder: Path) -> dict:
    try:
        data = json.loads((folder / LOG).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def serve(work: Path) -> None:
    from mcp.server.mcpserver import Image, MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    server, edited = MCPServer("photos"), work / "edited"

    def path_of(photo: int, original: bool = False) -> Path:
        name = f"{int(photo):02d}.jpg"
        if not (work / "photos" / name).is_file():
            raise ToolError("없는 사진 번호입니다")
        return edited / name if not original and (edited / name).is_file() else work / "photos" / name

    def view(path: Path, area: list[float] | None = None) -> Image:
        cut = ""
        if area:
            x, y, w, h = _box(area, *size(path))
            cut = f"crop={w}:{h}:{x}:{y},"
        shape = f"{cut}scale={VIEW_EDGE}:{VIEW_EDGE}:force_original_aspect_ratio=decrease"
        return Image(data=_ffmpeg("-i", path, "-vf", shape, "-frames:v", "1", "-q:v", "4", "-f", "mjpeg", "-"), format="jpeg")

    @server.tool()
    def edit(photo: int, brightness: float = 0, warmth: float = 0, rotate: float = 0, crop: list[float] | None = None,
             cover: list[list[float]] | None = None) -> Image:
        """Edit one photo and see the result. Every call starts again from the original, so give all the values together;
        a call without values removes the edit. brightness and warmth: -20..20 (minus warmth = less yellow). rotate: degrees
        clockwise, -8..8. crop: [left, top, width, height] in percent, the part to keep (measured after rotating).
        cover: areas to make unreadable, each [left, top, width, height] in percent of the original photo."""
        source, target, log = path_of(photo, original=True), edited / f"{int(photo):02d}.jpg", read_log(edited)
        change = {k: v for k, v in dict(brightness=brightness, warmth=warmth, rotate=rotate, crop=crop, cover=cover).items() if v}
        try:
            # Forget the old result first: a failed edit must not leave one that looks finished.
            target.unlink(missing_ok=True)
            log.pop(str(int(photo)), None)
            if change:
                render(source, target, **change)
                log[str(int(photo))] = change
            edited.mkdir(exist_ok=True)
            (edited / LOG).write_text(json.dumps(log), encoding="utf-8")
            return view(path_of(photo))
        except PhotoError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    def zoom(photo: int, area: list[float]) -> Image:
        """Look closely at part of a photo as it is now (edited, if it was): [left, top, width, height] in percent."""
        try:
            return view(path_of(photo), area)
        except PhotoError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    def card(photo: int, title: str = "", kicker: str = "", sub: str = "", name: str = "", note: str = "", at: str = "bottom") -> Image:
        """See a photo with words on it, exactly as it will be published. Cover: title (up to 2 lines, split with \\n), kicker
        (small gold line above), sub (small line below). Dish: name and note. at: top or bottom, wherever no food is.
        Nothing is saved: write the words into post.json."""
        import cards
        words, target = dict(title=title, kicker=kicker, sub=sub, name=name, note=note, at=at), work / "card-preview.jpg"
        try:
            keys = ("kicker", "title", "sub") if title else ("name", "note")
            if not (words := cards.clean(words, keys)):
                raise PhotoError("title이나 name이 필요합니다")
            (cards.cover if title else cards.dish)(path_of(photo), target, **words)
            return view(target)
        except PhotoError as exc:
            raise ToolError(str(exc)) from exc

    server.run("stdio")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "mcp":
        sys.exit(__doc__)
    serve(Path(sys.argv[2]).resolve())
