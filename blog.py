"""Line breaks that survive a phone screen.

Naver's mobile page cuts lines anywhere, even inside a word ("구성됐 / 어요."). So the text is broken beforehand at spaces,
into lines that always fit.
"""
import re

LINE_WIDTH = 17  # in Korean letters; a 360 px phone fits about 21, a narrow one 18
SHORT_LAST = 5  # no last line shorter than this if it can be avoided
PHOTO_RE = re.compile(r"\[사진 (\d+)(?::[^\]]*)?\]")


def width(text: str) -> float:
    return sum(1 if ord(ch) >= 0x1100 else .3 if ch in " .,:;'!|" else .58 for ch in text)


def wrap(sentence: str, limit: float = LINE_WIDTH) -> list[str]:
    """Break at spaces into lines of similar length, without a stray short last line."""
    words = sentence.split()
    best: list[tuple[float, list[str]]] = [(0, [])]
    for end in range(1, len(words) + 1):
        options = []
        for begin in range(end - 1, -1, -1):
            line = " ".join(words[begin:end])
            size = width(line)
            if size > limit and begin < end - 1:
                break
            last = end == len(words)
            cost = (400 if last and begin and size < SHORT_LAST else 0) if last else (limit - size) ** 2
            if not last and line[-1] in ",·)":
                cost *= .6  # a comma is a natural place to stop
            options.append((best[begin][0] + cost, best[begin][1] + [line]))
        best.append(min(options, key=lambda o: o[0]))
    return best[-1][1]


def layout(body: str, limit: float = LINE_WIDTH) -> str:
    """Every sentence starts a line and no line is wider than a phone. Photo marks stay on lines of their own."""
    out = []
    for line in body.replace("\r", "").split("\n"):
        line = line.strip()
        if not line or PHOTO_RE.fullmatch(line):
            out.append(line)
            continue
        mark, text = re.fullmatch(r"(#{1,6} |[-•] |\d{1,2}\. )?(.*)", line).groups()
        sentences = [text] if mark else re.sub(r"([.!?…][\"'”’)]*)\s+(?=\S)", r"\1\n", text).split("\n")
        lines = [piece for s in sentences for piece in wrap(s, limit)]
        out += [(mark or "") + lines[0], *lines[1:]] if lines else []
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
