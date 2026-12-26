"""The words of a document and where they sit on the page.

Known layouts are recognised and read from these, without a model. Words come from
the text layer, or for scans from a local OCR engine when one is installed
(`pip install intakeflow[ocr]`). Coordinates are points on an upright page that is
612 wide, so a scan and its original line up.
"""

from __future__ import annotations

import io
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any

from .pdf import _PDFIUM, TEXT_LAYER_MIN_CHARS, render_page_png

log = logging.getLogger(__name__)
WIDTH = 612.0


@dataclass(slots=True)
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    page: int = 0

    @property
    def mid(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Line:
    """Words on one baseline, split into segments where there is a wide gap."""

    words: list[Word]
    segments: list[tuple[int, int]] = field(default_factory=list)  # [start, end) into words

    @property
    def page(self) -> int:
        return self.words[0].page

    @property
    def y(self) -> float:
        return self.words[0].y0

    @property
    def height(self) -> float:
        return max(w.y1 - w.y0 for w in self.words)

    def text(self, a: int = 0, b: int | None = None) -> str:
        return " ".join(w.text for w in self.words[a:b])


@dataclass
class DocumentWords:
    lines: list[Line]
    source: str = "text"  # text | ocr | none
    pages: int = 1

    @property
    def text(self) -> str:
        return "\n".join(ln.text() for ln in self.lines)


def _group(words: list[Word]) -> list[Line]:
    lines: list[Line] = []
    for page in sorted({w.page for w in words}):
        rows: list[list[Word]] = []
        for w in sorted((w for w in words if w.page == page), key=lambda w: (w.mid, w.x0)):
            row = rows[-1] if rows else None
            if row is not None:
                mid = sum(x.mid for x in row) / len(row)
                if abs(w.mid - mid) <= 0.45 * min(max(w.y1 - w.y0, 4), max(x.y1 - x.y0 for x in row) or 4):
                    row.append(w)
                    continue
            rows.append([w])
        for row in rows:
            row.sort(key=lambda w: w.x0)
            size = sorted(w.y1 - w.y0 for w in row)[len(row) // 2] or 8
            cuts = [0] + [i for i in range(1, len(row)) if row[i].x0 - row[i - 1].x1 > max(5.0, 0.75 * size)] + [len(row)]
            lines.append(Line(row, list(zip(cuts, cuts[1:]))))
    return lines


def _is_picture(page: Any) -> bool:
    """A scanned page: one image covers most of it. Text on such a page was put there by a scanner's own OCR."""
    import pypdfium2.raw as raw

    w, h = page.get_size()
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        x0, y0, x1, y1 = obj.get_bounds() if hasattr(obj, "get_bounds") else obj.get_pos()
        if (x1 - x0) * (y1 - y0) > 0.7 * w * h:
            return True
    return False


def _text_layer(pdf: bytes, max_pages: int) -> tuple[list[Word], list[int], int, bool]:
    """Words of every page with a text layer, the pages without one, and whether a scanner guessed any of the text."""
    import pypdfium2 as pdfium

    words: list[Word] = []
    scans: list[int] = []
    guessed = False
    with _PDFIUM:
        doc = pdfium.PdfDocument(pdf)
        try:
            n = min(len(doc), max_pages)
            for p in range(n):
                page = doc[p]
                tp = page.get_textpage()
                count = tp.count_chars()
                text = tp.get_text_range() if count else ""
                if len(text.strip()) < TEXT_LAYER_MIN_CHARS:
                    scans.append(p)
                    continue
                guessed = guessed or _is_picture(page)
                l0, b0, r0, t0 = page.get_cropbox()
                turn = page.get_rotation() % 360
                w, h = r0 - l0, t0 - b0
                scale = WIDTH / ((h if turn in (90, 270) else w) or WIDTH)
                cur: list[Any] | None = None

                def flush(cur: list[Any] | None, p: int = p) -> None:
                    if cur and cur[0].strip():
                        words.append(Word(cur[0], *cur[1:5], page=p))

                for i in range(count):
                    ch = tp.get_text_range(i, 1)
                    if not ch or ch.isspace() or ch == "\ufffe":
                        flush(cur)
                        cur = None
                        continue
                    x0, y0, x1, y1 = tp.get_charbox(i, loose=True)
                    x0, x1, y0, y1 = x0 - l0, x1 - l0, h - (y1 - b0), h - (y0 - b0)
                    if turn == 90:
                        x0, y0, x1, y1 = h - y1, x0, h - y0, x1
                    elif turn == 180:
                        x0, y0, x1, y1 = w - x1, h - y1, w - x0, h - y0
                    elif turn == 270:
                        x0, y0, x1, y1 = y0, w - x1, y1, w - x0
                    x0, y0, x1, y1 = x0 * scale, y0 * scale, x1 * scale, y1 * scale
                    if cur and abs(y0 - cur[2]) < 0.5 * (y1 - y0) and -2 < x0 - cur[3] < 0.22 * (y1 - y0):
                        cur[0] += ch
                        cur[2], cur[3], cur[4] = min(cur[2], y0), max(cur[3], x1), max(cur[4], y1)
                    else:
                        flush(cur)
                        cur = [ch, x0, y0, x1, y1]
                flush(cur)
            return words, scans, n, guessed
        finally:
            doc.close()


_ocr_lock = threading.Lock()
_ocr_engine: Any = None


def ocr_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import rapidocr  # noqa: F401
    except ImportError:
        return False
    return True


def recognise(img: Any) -> list[tuple[Any, str]]:
    """The phrases on an image, each with its four corners. Runs on this machine: the models come with the package."""
    global _ocr_engine
    import numpy as np

    with _ocr_lock:
        if _ocr_engine is None:
            from rapidocr import RapidOCR

            # a low threshold: on noisy faxes whole columns are missed otherwise, and clean pages give the same phrases
            _ocr_engine = RapidOCR(params={"Global.log_level": "warning", "Det.box_thresh": 0.3})
        found = _ocr_engine(np.asarray(img))
    return [] if found.boxes is None else list(zip(found.boxes.tolist(), found.txts, strict=True))


def _ocr(pdf: bytes, pages: list[int]) -> list[Word]:
    from PIL import Image

    out: list[Word] = []
    for p in pages:
        img = Image.open(io.BytesIO(render_page_png(pdf, p, dpi=170, max_side=2200))).convert("RGB")
        scale = WIDTH / img.width
        for box, text in recognise(img):
            x0, x1 = min(q[0] for q in box) * scale, max(q[0] for q in box) * scale
            y0, y1 = min(q[1] for q in box) * scale, max(q[1] for q in box) * scale
            n = max(len(text), 1)
            for m in re.finditer(r"\S+", text):  # the engine returns phrases: place each word by its share of the width
                out.append(Word(m.group(), x0 + (x1 - x0) * m.start() / n, y0, x0 + (x1 - x0) * m.end() / n, y1, page=p))
    return out


def document_words(pdf: bytes, ocr: bool = False, max_pages: int = 60) -> DocumentWords:
    words, scans, n, guessed = _text_layer(pdf, max_pages)
    if not scans:
        return DocumentWords(_group(words), "ocr" if guessed else "text", n)
    if ocr and ocr_available():
        return DocumentWords(_group(words + _ocr(pdf, scans)), "ocr", n)
    return DocumentWords(_group(words), "none", n)


def as_text(doc: DocumentWords, columns: int = 150) -> str:
    """The pages as plain text that keeps the columns apart, for a model that gets text instead of page images."""
    out: list[str] = []
    page = -1
    for ln in doc.lines:
        if ln.page != page:
            page = ln.page
            out.append(f"--- page {page + 1} ---")
        row = ""
        for a, b in ln.segments:
            at = round(ln.words[a].x0 / WIDTH * columns)
            row = (row + "  " if row else "").ljust(at) + ln.text(a, b)
        # Runs of spaces cost tokens and carry nothing beyond "another column".
        out.append(re.sub(r" {9,}", " " * 8, row.rstrip()))
    return "\n".join(out)
