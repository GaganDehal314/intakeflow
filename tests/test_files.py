"""Office files, highlights and exports."""

from __future__ import annotations

import csv
import io
import json
import zipfile

import openpyxl
import pytest
from conftest import make_pipeline, summit_order, text_pdf
from pypdf import PdfReader, PdfWriter

from intakeflow import pdf as pdfu
from intakeflow.highlights import highlight_boxes
from intakeflow.models import Attachment, ExtractedDocument, FieldValue, Job, PageInfo

TEXT = "a page with enough words on it to count as a text layer"


def convert(name: str, data: bytes) -> str:
    att = Attachment(filename=name, content_type=pdfu.guess_type(name), data=data)
    assert pdfu.is_supported(att)
    return "\n".join(pdfu.page_texts(pdfu.to_pdf(att)))


def test_spreadsheets_and_word_become_pages():
    wb = openpyxl.Workbook()
    wb.active.append(["PO", None, "S-9 <b>&"])
    hidden = wb.create_sheet("secret")
    hidden.sheet_state = "hidden"
    hidden.append(["do not read"])
    buf = io.BytesIO()
    wb.save(buf)
    text = convert("po.xlsx", buf.getvalue())
    assert "S-9 <b>&" in text and "do not read" not in text

    assert "Ä-1" in convert("po.csv", "item;qty\nÄ-1;4\n".encode("cp1252"))

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    doc = f'<w:document {ns}><w:body><w:p><w:r><w:t>Order 77</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>HX-1</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", doc)
    text = convert("po.docx", buf.getvalue())
    assert "Order 77" in text and "HX-1" in text


def test_a_damaged_or_locked_file_says_so(tmp_path, script):
    w = PdfWriter()
    w.append(PdfReader(io.BytesIO(text_pdf(TEXT))))
    w.encrypt("secret")
    buf = io.BytesIO()
    w.write(buf)
    p = make_pipeline(tmp_path, "purchase_order", script)
    p.enqueue_files([("locked.pdf", buf.getvalue()), ("broken.pdf", b"%PDF-1.4 nonsense")])
    p.process_next()
    errors = {j.attachment_name: j.error for j in p.jobs.list("failed")}
    assert "password" in errors["locked.pdf"] and "could not be opened" in errors["broken.pdf"]


PO = "PO S-1 | 12/14/2026\nitem | qty | price\nHX-1 | 12 | 38.00\nHX-2 | 12 | 1,250.50\nHX-1 | 12 | 38.00"


def boxes_for(rotation: int = 0):
    fv = lambda v: FieldValue(value=v, confidence=1, page=1)  # noqa: E731
    line = lambda n, q, u: {"item": fv(n), "quantity": fv(q), "unit_price": fv(u)}  # noqa: E731
    job = Job(tenant="t", source="s", message_id="m", pages=[PageInfo(index=0, rotation=(360 - rotation) % 360)], document=ExtractedDocument(
        document_type="po", header={"po_date": fv("2026-12-14"), "ghost": fv("NOT THERE")},
        lines=[line("HX-1", 12, 38.0), line("HX-2", 12, 1250.5), line("HX-1", 12, 38.0)]))
    data = text_pdf(PO)
    if rotation:
        r = PdfReader(io.BytesIO(data))
        r.pages[0].rotate(rotation)
        w = PdfWriter()
        w.append(r)
        buf = io.BytesIO()
        w.write(buf)
        data = buf.getvalue()
    return highlight_boxes(job, data)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_highlights_point_at_the_right_row(rotation):
    b = boxes_for(rotation)
    assert "header.ghost" not in b
    x, y, w, h = b["header.po_date"]["boxes"][0]
    assert abs(x - 160 / 612) < 0.01 and abs(y - (792 - 750) / 792) < 0.02 and w > h  # page as shown is upright again
    rows = [b[f"lines[{i}].quantity"]["boxes"][0][1] for i in range(3)]
    assert rows[0] < rows[1] < rows[2]  # "12" is on every row: each line gets its own
    assert abs(b["lines[1].unit_price"]["boxes"][0][1] - rows[1]) < 0.005


def test_export_formats(tmp_path, script):
    def out(fmt, **kw):
        def m(c):
            c["outputs"]["purchase_order"].update(format=fmt, filename="{header.po_number}." + fmt, **kw)
        return m

    from conftest import make_tenant

    for fmt in ("csv", "xlsx", "json"):
        sub = tmp_path / fmt
        sub.mkdir()
        make_tenant(sub, "purchase_order", out(fmt, **({"escape_formulas": True} if fmt != "json" else {"columns": []})))
        summit_order(script, "S-1", description="=HYPERLINK(1)", vendor_item_number="HX-1420-ZP")
        p = make_pipeline(sub, "purchase_order", script)
        p.enqueue_files([("po.pdf", text_pdf(TEXT))], sender="jake@summithw.com")
        p.process_next()
        [job] = p.jobs.list()
        path = job.outputs[0]
        if fmt == "csv":
            [row] = csv.DictReader(open(path, newline=""))
        elif fmt == "xlsx":
            ws = openpyxl.load_workbook(path).active
            head, vals = list(ws.iter_rows(values_only=True))
            row = dict(zip(head, vals))
        else:
            d = json.load(open(path))
            assert d["header"]["po_number"] == "S-1" and d["lines"][0]["resolved"]["item_number"] == "HX-1420-ZP"
            continue
        assert row["ITEM_NO"] == "HX-1420-ZP" and row["CUSTOMER_PO"] == "S-1"


def test_formulas_in_exports_are_neutralised_when_asked():
    from intakeflow.agents.export import _escape_formula

    assert _escape_formula("=1+1") == "'=1+1" and _escape_formula("@x")[0] == "'"
    assert _escape_formula("-12.50") == "-12.50" and _escape_formula("HX-1") == "HX-1"
