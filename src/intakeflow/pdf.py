"""Document normalization: everything becomes a PDF, pages are inspected,
and a cleaned PDF (relevant pages only, upright) is produced for extraction."""

from __future__ import annotations

import io
import logging
import re
import threading
from collections.abc import Callable
from typing import Any

from PIL import Image
from pypdf import PdfReader, PdfWriter

from .models import Attachment, PageInfo

log = logging.getLogger(__name__)

PDF_TYPES = {"application/pdf", "application/x-pdf"}
IMAGE_TYPES = {"image/tiff", "image/png", "image/jpeg", "image/jpg", "image/gif", "image/bmp", "image/webp"}
EXT_TYPES = {
    ".pdf": "application/pdf",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".csv": "text/csv",
}
OFFICE_TYPES = {EXT_TYPES[".xlsx"], EXT_TYPES[".docx"], EXT_TYPES[".csv"]}

TEXT_LAYER_MIN_CHARS = 40
_PDFIUM = threading.Lock()  # pdfium is not thread-safe


def guess_type(filename: str, declared: str = "") -> str:
    declared = (declared or "").lower().split(";")[0].strip()
    if declared in PDF_TYPES or declared in IMAGE_TYPES or declared in OFFICE_TYPES:
        return declared
    for ext, t in EXT_TYPES.items():
        if filename.lower().endswith(ext):
            return t
    return declared or "application/octet-stream"


MIN_IMAGE_SIDE_PX = 600  # logos, signature images and icons are smaller than any scanned page


def is_supported(att: Attachment) -> bool:
    """PDFs, and images that could plausibly be a scanned page (not logos or broken inline images)."""
    t = guess_type(att.filename, att.content_type)
    if t in PDF_TYPES or t in OFFICE_TYPES:
        return True
    if t not in IMAGE_TYPES:
        return False
    try:
        with Image.open(io.BytesIO(att.data)) as img:
            return max(img.size) >= MIN_IMAGE_SIDE_PX
    except Exception:
        return False


def to_pdf(att: Attachment) -> bytes:
    """PDF passthrough; images (incl. multi-page fax TIFFs), Excel, Word and CSV files are converted."""
    t = guess_type(att.filename, att.content_type)
    if t in PDF_TYPES:
        return att.data
    if t in OFFICE_TYPES:
        from .office import office_to_pdf

        return office_to_pdf(att.data, t)
    img = Image.open(io.BytesIO(att.data))
    frames = []
    try:
        i = 0
        while True:
            img.seek(i)
            frames.append(img.convert("RGB").copy())
            i += 1
    except EOFError:
        pass
    out = io.BytesIO()
    frames[0].save(out, format="PDF", save_all=True, append_images=frames[1:], resolution=200)
    return out.getvalue()


def _reader(pdf: bytes) -> PdfReader:
    r = PdfReader(io.BytesIO(pdf))
    if r.is_encrypted:
        r.decrypt("")  # many system PDFs are "encrypted" with an empty password
    return r


def page_count(pdf: bytes) -> int:
    return len(_reader(pdf).pages)


def page_texts(pdf: bytes, max_pages: int = 60) -> list[str]:
    texts = []
    for page in _reader(pdf).pages[:max_pages]:
        try:
            texts.append(page.extract_text() or "")
        except Exception:  # malformed content streams happen in the wild
            texts.append("")
    return texts


def inspect_pages(pdf: bytes, max_pages: int = 60) -> list[PageInfo]:
    return [
        PageInfo(index=i, has_text_layer=len(t.strip()) >= TEXT_LAYER_MIN_CHARS)
        for i, t in enumerate(page_texts(pdf, max_pages))
    ]


def render_page_png(pdf: bytes, index: int, dpi: int = 100, rotation: int = 0, max_side: int = 1600) -> bytes:
    import pypdfium2 as pdfium

    with _PDFIUM:
        doc = pdfium.PdfDocument(pdf)
        try:
            page = doc[index]
            img = page.render(scale=dpi / 72).to_pil().convert("RGB")
        finally:
            doc.close()
    if rotation:
        # rotation = clockwise degrees needed to make the page upright
        img = img.rotate(-rotation, expand=True)
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def find_boxes(pdf: bytes, wanted: list[tuple[str, int, list[str]]], rotations: dict[int, int],
               scans: Callable[[int, list[str]], tuple[float, list[list[list[float]]]]] | None = None) -> dict[str, dict]:
    """Where on the page each value was read, for highlighting in the review screen.

    `wanted` is (field path, page index, texts to look for in order of preference). Boxes are
    fractions of the page as shown (upright), so they fit any image size. For pages without a
    text layer the places come from `scans` (see scan_words.py), or there are none.

    The same number often appears many times on an order. The values of one line item sit on
    one row, so a line's most distinctive value fixes the row and the others are taken from it.
    """
    import pypdfium2 as pdfium

    found: dict[str, tuple[int, list[list[list[float]]]]] = {}  # path -> page, every place it appears
    scanned: list[tuple[str, int, list[str]]] = []
    slope: dict[int, float] = {}  # how much a line of print climbs over the width of a crooked scan
    with _PDFIUM:
        doc = pdfium.PdfDocument(pdf)
        try:
            pages: dict[int, tuple] = {}
            for key, index, texts in wanted:
                if index < 0 or index >= len(doc):
                    continue
                if index not in pages:
                    page = doc[index]
                    pages[index] = (page, page.get_textpage())
                page, tp = pages[index]
                if scans and tp.count_chars() < TEXT_LAYER_MIN_CHARS:
                    scanned.append((key, index, texts))
                    continue
                for text in texts:
                    text = " ".join(text.split())
                    if not text or (len(text) < 2 and not text.isdigit()):
                        continue
                    search = tp.search(text, match_case=False, match_whole_word=len(text) < 6)
                    hits = []
                    while len(hits) < 40 and (hit := search.get_next()):
                        start, length = hit
                        if text[-1].isdigit() and re.match(r"[.,]\d", tp.get_text_range(start + length, 2) if start + length + 2 <= tp.count_chars() else ""):
                            continue  # 99 inside 99.50
                        rects = [tp.get_rect(i) for i in range(tp.count_rects(*hit))]
                        if rects:
                            hits.append([_to_view(r, page, rotations.get(index, 0)) for r in rects])
                    if hits:
                        found[key] = (index, hits)
                        break
        finally:
            doc.close()

    for key, index, texts in scanned:  # after the lock is free: the recogniser has to render the page
        assert scans is not None
        slope[index], places = scans(index, texts)
        if places:
            found[key] = (index, places)
    found = {key: found[key] for key, _, _ in wanted if key in found}

    def row_of(key: str) -> str:
        return key.split(".")[0] if key.startswith("lines[") else ""

    def mid(hit: list[list[float]], index: int) -> float:
        x, y, w, h = hit[0]
        return y + h / 2 - slope.get(index, 0.0) * (x + w / 2)

    anchors: dict[str, tuple[int, float]] = {}
    taken: set[tuple[int, float]] = set()
    for row in dict.fromkeys(row_of(k) for k in found if row_of(k)):  # in line order
        k = min((k for k in found if row_of(k) == row), key=lambda k: len(found[k][1]))
        index, hits = found[k]
        # Identical rows (the same item ordered twice): each line takes the next one down.
        near = 0.006 if index in slope else 0.0005
        free = [h for h in hits if not any(i == index and abs(mid(h, index) - y) <= near for i, y in taken)] or hits
        anchors[row] = (index, mid(free[0], index))
        taken.add(anchors[row])
    out: dict[str, dict] = {}
    used: set[tuple] = set()
    for key, (index, hits) in found.items():
        anchor = anchors.get(row_of(key))
        if anchor and anchor[0] == index:
            off = lambda h, a=anchor: abs(mid(h, a[0]) - a[1])  # noqa: E731
            hits = sorted(hits, key=off)
            if len(hits) > 1 and off(hits[0]) > (0.02 if index in slope else 0.05):
                continue  # only found far from this line: better no box than a wrong one
            # 2 pallets, 2 pieces: two values of one line do not share a place when there are two.
            hits = [h for h in hits if off(h) < off(hits[0]) + 0.006 and (index, *h[0]) not in used] or hits
            used.add((index, *hits[0][0]))
        out[key] = {"page": index + 1, "boxes": hits[0]}
    return out


def _to_view(rect: tuple, page: Any, extra_rotation: int) -> list[float]:
    """PDF points (origin bottom-left, unrotated) -> [left, top, width, height] fractions of the upright page."""
    l0, b0, r0, t0 = page.get_cropbox()
    w, h = (r0 - l0) or 1, (t0 - b0) or 1
    x1, x2 = (rect[0] - l0) / w, (rect[2] - l0) / w
    y1, y2 = 1 - (rect[3] - b0) / h, 1 - (rect[1] - b0) / h
    for _ in range(((page.get_rotation() + extra_rotation) % 360) // 90):  # each turn is 90 degrees clockwise
        x1, x2, y1, y2 = 1 - y2, 1 - y1, x1, x2
    return [round(v, 5) for v in (x1, y1, x2 - x1, y2 - y1)]


KEEP_ROLES = {"order_content", "unknown"}


def kept_pages(pages: list[PageInfo]) -> list[PageInfo]:
    """Pages clean_pdf keeps, in order (all pages if none qualify)."""
    kept = [p for p in pages if p.role in KEEP_ROLES]
    return kept or list(pages)


def clean_pdf(pdf: bytes, pages: list[PageInfo], keep_roles: set[str] | None = None) -> bytes:
    """Subset to relevant pages and rotate each upright."""
    keep_roles = keep_roles or KEEP_ROLES
    reader = _reader(pdf)
    writer = PdfWriter()
    kept = 0
    for info in pages:
        if info.role not in keep_roles:
            continue
        page = reader.pages[info.index]
        if info.rotation:
            page.rotate(info.rotation)
        writer.add_page(page)
        kept += 1
    if kept == 0:  # never send an empty document; fall back to everything
        for page in reader.pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
