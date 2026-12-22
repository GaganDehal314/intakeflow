"""Excel, Word, CSV and plain-text (email body) documents, laid out as PDF pages.

Everything downstream works on PDFs: the model reads them, reviewers see them and
values point back to a page. The layout only has to be readable, not faithful.
"""

from __future__ import annotations

import csv
import io
import zipfile
from html import escape
from typing import Any
from xml.etree import ElementTree

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

MAX_ROWS = 3000
MAX_COLS = 30
MAX_XML_BYTES = 50_000_000  # guards against zip bombs
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _build(story: list, wide: bool = False) -> bytes:
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=landscape(letter) if wide else letter, leftMargin=36, rightMargin=36,
                      topMargin=36, bottomMargin=36).build(story)
    return buf.getvalue()


def _table(rows: list[list[Any]], width: float) -> LongTable:
    st = getSampleStyleSheet()["BodyText"]
    st.fontSize, st.leading = 8, 10
    n = max(len(r) for r in rows)
    longest = [max([4] + [min(len(str(r[i])), 40) for r in rows if i < len(r) and r[i] is not None]) for i in range(n)]
    total = sum(longest)
    cells = [[Paragraph(escape("" if i >= len(r) or r[i] is None else str(r[i])[:2000]), st) for i in range(n)] for r in rows]
    t = LongTable(cells, colWidths=[width * w / total for w in longest])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
    return t


def _trim(rows: list[list[Any]]) -> list[list[Any]]:
    """Drop empty rows and columns, which spreadsheets are full of."""
    rows = [r[:200] for r in rows if any(c not in (None, "") for c in r)][: MAX_ROWS + 1]
    if not rows:
        return []
    n = max(len(r) for r in rows)
    used = [i for i in range(n) if any(i < len(r) and r[i] not in (None, "") for r in rows)]
    if len(rows) > MAX_ROWS or len(used) > MAX_COLS:
        raise ValueError(f"spreadsheet is too large (limit {MAX_ROWS} rows, {MAX_COLS} columns)")
    return [[r[i] if i < len(r) else None for i in used] for r in rows]


def _check_zip(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_XML_BYTES * 4:
            raise ValueError("file is too large when unpacked")


def _xlsx(data: bytes) -> bytes:
    import openpyxl

    _check_zip(data)
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    h = getSampleStyleSheet()["Heading3"]
    story: list = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append([c.date().isoformat() if hasattr(c, "date") else c for c in r])
            if len(rows) > MAX_ROWS * 3:
                break
        rows = _trim(rows)
        if rows:
            story += ([PageBreak()] if story else []) + [Paragraph(escape(ws.title), h), _table(rows, 720)]
    if not story:
        raise ValueError("the workbook has no visible data")
    return _build(story, wide=True)


def _csv(data: bytes) -> bytes:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        dialect: Any = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = _trim([list(r) for r in csv.reader(io.StringIO(text), dialect)])
    if not rows:
        raise ValueError("the file is empty")
    return _build([_table(rows, 720)], wide=True)


def _docx(data: bytes) -> bytes:
    _check_zip(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.getinfo("word/document.xml").file_size > MAX_XML_BYTES:
            raise ValueError("document is too large")
        raw = z.read("word/document.xml")
    if b"<!DOCTYPE" in raw[:2000]:
        raise ValueError("document is not valid")
    body = ElementTree.fromstring(raw).find(f"{_W}body")
    st = getSampleStyleSheet()["BodyText"]
    story: list = []

    def text(el: Any) -> str:
        out = []
        for n in el.iter():
            if n.tag == f"{_W}t":
                out.append(n.text or "")
            elif n.tag in (f"{_W}tab", f"{_W}br"):
                out.append(" ")
        return "".join(out)

    for el in body if body is not None else []:
        if el.tag == f"{_W}p" and text(el).strip():
            story.append(Paragraph(escape(text(el)), st))
        elif el.tag == f"{_W}tbl":
            rows = _trim([[text(c).strip() for c in r.findall(f"{_W}tc")] for r in el.findall(f"{_W}tr")])
            if rows:
                story += [_table(rows, 540), Spacer(1, 8)]
    if not story:
        raise ValueError("the document has no text")
    return _build(story)


def office_to_pdf(data: bytes, content_type: str) -> bytes:
    if content_type == "text/csv":
        return _csv(data)
    return _xlsx(data) if "spreadsheet" in content_type else _docx(data)


def text_to_pdf(title: str, text: str) -> bytes:
    """An email whose body is the order itself."""
    st = getSampleStyleSheet()
    story: list = [Paragraph(escape(title or "(no subject)"), st["Heading2"])]
    for line in text.splitlines():
        story.append(Paragraph(escape(line).replace("\t", "&nbsp;&nbsp;&nbsp;&nbsp;"), st["BodyText"]) if line.strip() else Spacer(1, 6))
    return _build(story)
