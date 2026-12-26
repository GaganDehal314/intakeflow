"""What happens to a page between the printer and the inbox: stamps, pen marks, folds, fax lines, a phone camera.

`paper()` returns a scanned PDF, `phone()` a JPEG. The marks never touch the meaning of a page: a stamp or a tick
stands beside the text, so the label of a document stays what the generator wrote. Same input, same file.
"""

from __future__ import annotations

import io
import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).parent / "fonts"
INK = {"blue": (24, 38, 122), "black": (28, 28, 34), "red": (176, 28, 30), "green": (18, 104, 62)}
PENS = {"caveat": "Caveat-Bold.ttf", "kalam": "Kalam-Regular.ttf", "reenie": "ReenieBeanie.ttf"}
DPI = 130

Mark = tuple  # (kind, x, y, ...): x and y are fractions of the page


def pages(pdf: bytes, dpi: int = DPI) -> list[Image.Image]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    return [doc[i].render(scale=dpi / 72).to_pil().convert("RGB") for i in range(len(doc))]


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / PENS.get(name, name)), size)


def _lay(page: Image.Image, layer: Image.Image, x: float, y: float, tilt: float, strength: float = 1.0) -> None:
    """Ink darkens the paper: multiply instead of covering what is printed."""
    layer = layer.rotate(tilt, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    if strength < 1:
        layer = Image.blend(Image.new("RGB", layer.size, "white"), layer, strength)
    at = (round(x * page.width), round(y * page.height))
    box = (at[0], at[1], min(page.width, at[0] + layer.width), min(page.height, at[1] + layer.height))
    under = page.crop(box)
    page.paste(ImageChops.multiply(under, layer.crop((0, 0, *under.size))), box)


def pen(x: float, y: float, text: str, size: int = 34, ink: str = "blue", tilt: float = 2, hand: str = "caveat") -> Mark:
    return ("pen", x, y, text, size, ink, tilt, hand)


def stamp(x: float, y: float, lines: str, ink: str = "red", tilt: float = 5, size: int = 26) -> Mark:
    return ("stamp", x, y, lines, ink, tilt, size)


def marker(x: float, y: float, w: float, h: float = 0.016) -> Mark:
    return ("marker", x, y, w, h)


def ring(x: float, y: float, r: float = 0.1) -> Mark:
    return ("ring", x, y, r)


def tick(x: float, y: float, ink: str = "blue") -> Mark:
    return ("tick", x, y, ink)


def _draw(page: Image.Image, mark: Mark, rng: random.Random) -> None:
    kind, x, y, *rest = mark
    if kind == "pen":
        text, size, ink, tilt, hand = rest
        f = _font(hand, size)
        l, t, r, b = ImageDraw.Draw(page).multiline_textbbox((0, 0), text, font=f)
        layer = Image.new("RGB", (int(r) + 12, int(b) + 12), "white")
        ImageDraw.Draw(layer).multiline_text((6, 4), text, font=f, fill=INK[ink])
        _lay(page, layer, x, y, tilt)
    elif kind == "stamp":
        text, ink, tilt, size = rest
        f = ImageFont.load_default(size)
        l, t, r, b = ImageDraw.Draw(page).multiline_textbbox((0, 0), text, font=f, align="center", spacing=6)
        layer = Image.new("RGB", (int(r) + 36, int(b) + 34), "white")
        d = ImageDraw.Draw(layer)
        d.rounded_rectangle((3, 3, layer.width - 4, layer.height - 4), 8, outline=INK[ink], width=4)
        d.multiline_text((18, 12), text, font=f, fill=INK[ink], align="center", spacing=6)
        # A rubber stamp never prints evenly.
        gaps = Image.new("L", layer.size, 0)
        g = ImageDraw.Draw(gaps)
        for _ in range(layer.width * layer.height // 260):
            cx, cy, s = rng.randrange(layer.width), rng.randrange(layer.height), rng.randrange(1, 4)
            g.ellipse((cx, cy, cx + s, cy + s), fill=150)
        layer.paste((255, 255, 255), (0, 0), gaps)
        _lay(page, layer, x, y, tilt, 0.72)
    elif kind == "marker":
        w, h = rest
        layer = Image.new("RGB", (round(w * page.width), round(h * page.height)), (255, 240, 92))
        _lay(page, layer, x, y, 0.4)
    elif kind == "ring":
        r = round(rest[0] * page.width)
        layer = Image.new("RGB", (2 * r + 20, 2 * r + 20), "white")
        d = ImageDraw.Draw(layer)
        d.ellipse((10, 10, 2 * r + 10, 2 * r + 10), outline=(196, 160, 112), width=9)
        d.arc((13, 13, 2 * r + 7, 2 * r + 7), 40, 200, fill=(160, 118, 72), width=5)
        _lay(page, layer.filter(ImageFilter.GaussianBlur(2)), x, y, 0, 0.7)
    elif kind == "tick":
        s = 26
        layer = Image.new("RGB", (s + 8, s + 8), "white")
        ImageDraw.Draw(layer).line([(4, s * 0.6), (s * 0.35, s), (s, 4)], fill=INK[rest[0]], width=4, joint="curve")
        _lay(page, layer, x, y, 0)


def _fold(page: Image.Image, at: float, across: bool) -> None:
    """A crease: a dark hairline with a light edge."""
    d = ImageDraw.Draw(page, "RGBA")
    p = round(at * (page.width if across else page.height))
    for off, tone, a in ((-3, 120, 26), (-1, 90, 60), (0, 70, 84), (2, 255, 130), (4, 255, 60)):
        line = [(p + off, 0), (p + off + 4, page.height)] if across else [(0, p + off), (page.width, p + off + 3)]
        d.line(line, fill=(tone, tone, tone, a), width=2)


def _grain(page: Image.Image, rng: random.Random, amount: int = 1500) -> Image.Image:
    page = page.filter(ImageFilter.GaussianBlur(0.6))
    d = ImageDraw.Draw(page)
    d.point([(rng.randrange(page.width), rng.randrange(page.height)) for _ in range(page.width * page.height // amount)], fill=(150, 150, 150))
    return page


def _paper(page: Image.Image, tone: tuple[int, int, int]) -> Image.Image:
    return page if tone == (255, 255, 255) else ImageChops.multiply(page, Image.new("RGB", page.size, tone))


def _worked(pdf: bytes, marks: dict[int, list[Mark]] | list[Mark], folds: tuple, seed: int, tone: tuple[int, int, int], dpi: int = DPI) -> list[Image.Image]:
    rng = random.Random(seed)
    by_page = marks if isinstance(marks, dict) else {1: marks}
    out = []
    for n, page in enumerate(pages(pdf, dpi), 1):
        page = _paper(page, tone)
        for m in by_page.get(n, []):
            _draw(page, m, rng)
        for f in folds:
            _fold(page, abs(f), f < 0)
        out.append(page)
    return out


def _to_pdf(images: list[Image.Image], quality: int = 74) -> bytes:
    """One JPEG per page, drawn on a page of the same size: smaller and faster to open than raw pictures."""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, invariant=1)
    for img in images:
        jpg = io.BytesIO()
        img.save(jpg, format="JPEG", quality=quality)
        jpg.seek(0)
        w, h = img.width * 72 / DPI, img.height * 72 / DPI
        c.setPageSize((w, h))
        c.drawImage(ImageReader(jpg), 0, 0, w, h)
        c.showPage()
    c.save()
    return buf.getvalue()


def paper(pdf: bytes, marks: dict[int, list[Mark]] | list[Mark] = (), tilt: float = 0.6, folds: tuple = (), color: bool = True, seed: int = 1,
          tone: tuple[int, int, int] = (255, 255, 255)) -> bytes:
    """A page from the office scanner after a day on somebody's desk. A negative fold runs from top to bottom."""
    out = []
    for i, page in enumerate(_worked(pdf, marks or [], folds, seed, tone)):
        page = page.rotate(tilt * (1 if i % 2 == 0 else -0.5), expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(248, 248, 246))
        page = _grain(page, random.Random(seed + i))
        out.append(page if color else page.convert("L"))
    return _to_pdf(out)


def fax(pdf: bytes, marks: dict[int, list[Mark]] | list[Mark] = (), sender: str = "", seed: int = 1, tilt: float = 0.4) -> bytes:
    """Black and white at fax resolution, with the sender line on top and a streak from a dirty roller."""
    out = []
    for i, page in enumerate(_worked(pdf, marks or [], (), seed, (255, 255, 255), dpi=150)):
        rng = random.Random(seed + i)
        page = page.rotate(tilt, expand=True, fillcolor=(255, 255, 255)).convert("L").filter(ImageFilter.GaussianBlur(0.7))
        d = ImageDraw.Draw(page)
        d.text((40, 14), f"{sender}    P. {i + 1:02d}", font=ImageFont.load_default(20), fill=0)
        x = rng.randrange(page.width // 8, page.width * 7 // 8)
        bw = page.point(lambda v: 255 if v > 158 else 0)
        d = ImageDraw.Draw(bw)
        for y in range(0, page.height, 3):
            if rng.random() < 0.35:
                d.point((x + rng.randrange(-1, 2), y), fill=0)
        for _ in range(page.width * page.height // 2600):
            d.point((rng.randrange(page.width), rng.randrange(page.height)), fill=rng.choice((0, 255)))
        out.append(bw.resize((round(bw.width * DPI / 150), round(bw.height * DPI / 150)), Image.Resampling.LANCZOS))
    return _to_pdf(out, 70)


def _warp(size: tuple[int, int], corners: list[tuple[float, float]], w: int, h: int) -> list[float]:
    """The transform that maps the picture back to a page whose corners land at `corners`."""
    m, v = [], []
    for (x, y), (u, t) in zip(corners, [(0, 0), (w, 0), (w, h), (0, h)]):
        m += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -t * x, -t * y]]
        v += [u, t]
    for i in range(8):  # Gauss-Jordan elimination
        p = max(range(i, 8), key=lambda r: abs(m[r][i]))
        m[i], m[p], v[i], v[p] = m[p], m[i], v[p], v[i]
        d = m[i][i]
        m[i], v[i] = [a / d for a in m[i]], v[i] / d
        for r in range(8):
            if r != i and m[r][i]:
                k = m[r][i]
                m[r], v[r] = [a - k * c for a, c in zip(m[r], m[i])], v[r] - k * v[i]
    return v


def phone(pdf: bytes, marks: list[Mark] = (), folds: tuple = (), seed: int = 1, desk: tuple[int, int, int] = (58, 50, 44),
          tone: tuple[int, int, int] = (252, 250, 244), turn: float = 1.0) -> bytes:
    """A picture taken by hand: at an angle, on a dark table, with the shadow of whoever holds the phone."""
    rng = random.Random(seed)
    page = _worked(pdf, list(marks), folds, seed, tone, dpi=160)[0]
    w, h = page.size
    j = lambda: rng.randrange(-24, 25)  # noqa: E731
    k = 60 * turn
    corners = [(130 + j(), 120 + k + j()), (w + 90 + j(), 110 - k / 2 + j()), (w + 190 + j(), h + 90 - k / 2 + j()), (80 + j(), h + 70 + k + j())]
    size = (w + 270, h + 230)
    out = page.transform(size, Image.Transform.PERSPECTIVE, _warp(size, corners, w, h), Image.Resampling.BICUBIC, fillcolor=desk)
    small = Image.new("L", (size[0] // 8, size[1] // 8), 255)
    px, a = small.load(), rng.uniform(0.3, 0.9)
    for y in range(small.height):
        for x in range(small.width):
            px[x, y] = 255 - round(105 * max(0.0, min(1.0, (math.cos(a) * x / small.width + math.sin(a) * y / small.height) * 1.25 - 0.25)))
    shade = small.resize(size, Image.Resampling.BICUBIC)
    out = ImageChops.multiply(out, Image.merge("RGB", (shade, shade, shade.point(lambda v: v * 95 // 100)))).filter(ImageFilter.GaussianBlur(0.8))
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=76, dpi=(160, 160))
    return buf.getvalue()
