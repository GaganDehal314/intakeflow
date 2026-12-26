"""Where a value stands on a scan or a photo, so the review screen can point at it there too.

The model reads scans well but does not say where. A local text recogniser (`pip install intakeflow[ocr]`) does say where, and
reads worse: 0 for O, a dropped comma, half a handwritten word. So its text is never used as a value. It only has to resemble the
value the model read closely enough to find the place. Without the recogniser a scan simply has no marks.
"""

from __future__ import annotations

import io
import re
from functools import lru_cache
from typing import Any

from rapidfuzz import fuzz

from .pdf import render_page_png
from .words import _ocr_lock, ocr_available

Box = list[float]  # left, top, width, height, as fractions of the page
_ALIKE = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1", "!": "1", "S": "5", "B": "8", "Z": "2", ",": ".", ";": ".", "·": "."})


def _fold(text: str) -> tuple[str, list[int]]:
    """The characters that count, with look-alikes made equal, and where each one was."""
    kept = [(c.upper().translate(_ALIKE), i) for i, c in enumerate(text) if c.isalnum() or c in ".,;%/·|!"]
    return "".join(c for c, _ in kept), [i for _, i in kept]


@lru_cache(maxsize=64)
def _phrases(pdf: bytes, page: int, rotation: int) -> tuple[float, list[tuple[str, list[int], list[tuple[float, float]], str]]]:
    """Slope of the print, and per phrase its folded text, character positions, corners and text."""
    import numpy as np
    from PIL import Image

    from . import words

    img = Image.open(io.BytesIO(render_page_png(pdf, page, dpi=170, rotation=rotation, max_side=2200))).convert("RGB")
    with _ocr_lock:
        if words._ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR

            words._ocr_engine = RapidOCR()
        found, _ = words._ocr_engine(np.asarray(img))
    out: list[Any] = []
    slopes = []
    for quad, text, _score in found or []:
        q = [(float(x) / img.width, float(y) / img.height) for x, y in quad]
        out.append((*_fold(text), q, text))
        if q[1][0] - q[0][0] > 0.08:  # long enough to say how crooked the page lies
            slopes.append((q[1][1] - q[0][1]) / (q[1][0] - q[0][0]))
    return (sorted(slopes)[len(slopes) // 2] if slopes else 0.0), out


def _shares(text: str) -> list[float]:
    """How far into a phrase each character begins, as a share of its length. Print is not evenly wide: a comma takes half a digit."""
    at = [0.0]
    for c in text:
        at.append(at[-1] + (0.5 if c in " .,;:'|!iljI1()-/" and not c.isdigit() else 1.4 if c in "MWmw" else 1.0))
    return [x / (at[-1] or 1) for x in at]


def _part(quad: list[tuple[float, float]], a: float, b: float) -> Box:
    """The piece of a phrase from share a to share b of its length."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = quad
    pts = [(ax + (bx - ax) * t, ay + (by - ay) * t) for t in (a, b)] + [(dx + (cx - dx) * t, dy + (cy - dy) * t) for t in (a, b)]
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    return [round(v, 5) for v in (x0, y0, x1 - x0, y1 - y0)]


def places(pdf: bytes, page: int, rotation: int, texts: list[str]) -> tuple[float, list[list[Box]]]:
    """Slope of the page, and every place where one of `texts` (most specific first) seems to stand."""
    if not ocr_available():
        return 0.0, []
    slope, phrases = _phrases(pdf, page, rotation)
    for text in texts:
        want, _ = _fold(text)
        if not want or (len(want) < 2 and not want.isdigit()):
            continue
        hits = []
        for folded, at, quad, raw in phrases:
            share = _shares(raw)
            for m in re.finditer(re.escape(want), folded):
                a, b = at[m.start()], at[m.end() - 1] + 1
                if len(want) < 6 and ((a and raw[a - 1].isalnum()) or (b < len(raw) and raw[b].isalnum()) or (want[-1].isdigit() and re.match(r"[.,]\d", raw[b:b + 2]))):
                    continue  # 12 inside 120, 99 inside 99.50
                hits.append([_part(quad, share[a], share[b])])
        if not hits and len(want) >= 6:
            close = []
            for folded, at, quad, raw in phrases:
                if len(folded) >= 0.7 * len(want):
                    share = _shares(raw)
                    al = fuzz.partial_ratio_alignment(want, folded, score_cutoff=82)
                    if al and al.dest_end > al.dest_start:
                        a, b = share[at[al.dest_start]], share[at[al.dest_end - 1] + 1]
                        if al.dest_end == len(folded) and al.src_end < len(want):  # the end was not recognised, often a pen stroke after a printed label
                            b += (len(want) - al.src_end + 5) / max(len(raw), 1)
                        close.append((al.score, [_part(quad, a, min(b, 1 + (1 - quad[1][0]) / max(quad[1][0] - quad[0][0], 0.001)))]))
            best = max((s for s, _ in close), default=0)
            hits = [h for s, h in close if s == best]
        if hits:
            return slope, hits
    return slope, []
