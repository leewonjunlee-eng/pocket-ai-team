"""Photos for the Claude Code chat. Each one is uploaded by itself and kept as a file; the message only names the file,
and Claude opens it with Read. So neither the number of photos nor their total size is limited by a request."""
import io
import os
import re
import uuid
from pathlib import Path

from PIL import Image, ImageOps

FOLDER = Path(os.environ.get("CLAUDE_PHOTOS", Path.home() / ".local/share/hermes-web/photos")).resolve()
MAX_BYTES = 100_000_000  # one photo; only a guard against filling memory
PREVIEW_EDGE = 1024
SUFFIX = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}  # what Claude can open
NAME = r"[0-9a-f]{32}\.(?:jpg|png|webp|gif)"
NAME_RE = re.compile(NAME)
MARK_RE = re.compile(r"\s*\[첨부 사진: " + re.escape(str(FOLDER)) + rf"/({NAME})\]")
URL = "/api/claude/photos/"


class PhotoError(Exception):
    """Message is safe to show."""


def save(data: bytes) -> str:
    """Kept byte for byte, except that a photo lying on its side is turned: Claude does not read the EXIF orientation."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            suffix, turned = SUFFIX.get(image.format), image.getexif().get(0x0112, 1) != 1
            image.load()
            if turned or not suffix:
                out = io.BytesIO()
                ImageOps.exif_transpose(image).convert("RGB").save(out, "JPEG", quality=95)
                data, suffix = out.getvalue(), "jpg"
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise PhotoError("열 수 없는 사진입니다. JPG나 PNG로 올려 주세요") from exc
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{uuid.uuid4().hex}.{suffix}"
    (FOLDER / name).write_bytes(data)
    return name


def preview(name: str) -> bytes | None:
    if not NAME_RE.fullmatch(name) or not (FOLDER / name).is_file():
        return None
    with Image.open(FOLDER / name) as image:
        image.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
        out = io.BytesIO()
        image.convert("RGBA" if image.has_transparency_data else "RGB").save(out, "WEBP", quality=80)
    return out.getvalue()


def known(names: object) -> bool:
    return isinstance(names, list) and all(
        isinstance(n, str) and NAME_RE.fullmatch(n) and (FOLDER / n).is_file() for n in names)


def join(text: str, names: list[str]) -> str:
    """What Claude is sent."""
    return "\n\n".join(filter(None, [text, "\n".join(f"[첨부 사진: {FOLDER / n}]" for n in names)]))


def content(text: str) -> str | list[dict]:
    """The reverse, in the message shape messages.js draws."""
    names = MARK_RE.findall(text)
    if not names:
        return text
    rest = MARK_RE.sub("", text).strip()
    return [*([{"type": "text", "text": rest}] if rest else []),
            *({"type": "image_url", "image_url": {"url": URL + n}} for n in names)]


def title(text: str | None) -> str:
    """Session titles are cut by the SDK, so the mark may have lost its end."""
    text = text or ""
    return re.sub(r"\s*\[첨부 사진: .*", "", text, flags=re.S).strip() or ("사진" if text else "")


def readable(tool: str, args: dict) -> bool:
    """Opening an uploaded photo needs no approval: the user has just sent it."""
    path = args.get("file_path")
    return tool == "Read" and isinstance(path, str) and Path(path).resolve().parent == FOLDER
