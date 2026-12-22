"""End-to-end pipeline tests with a scripted model (no API calls)."""

from __future__ import annotations

import copy
import csv
import io
import json

from pypdf import PdfReader

from conftest import GREATLAKES_EXTRACT, MIDWEST_EXTRACT
from intakeflow import pdf as pdfu


def _csv(path: str) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def test_clean_po_is_held_with_precise_flags(pipeline, handler, samples):
    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    [job] = pipeline.process_file(samples / "po_midwest_clean.pdf", sender="Dana Ruiz <dana@midwestindustrial.com>")

    assert job.status == "needs_review"
    codes = {(f.code, f.field) for f in job.flags if f.severity == "error"}
    assert ("price_mismatch", "lines[2].unit_price") in codes  # contract 11.50 vs PO 12.95
    assert ("item_not_found", "lines[3].item") in codes  # ZZ-999 not in ERP
    # clean 1-page PDF: no page triage call
    assert "triage" not in [t for t, _ in handler.seen]

    doc = job.document
    assert doc.resolved["customer_id"] == "C10045"
    assert doc.resolved["ship_to_id"] == "ST02"
    items = [r.get("item_number") for r in doc.line_resolved]
    assert items[:3] == ["HX-1420-ZP", "NT-1420-SS", "GL-NIT-L"]  # direct, customer xref, legacy number
    assert [r.get("uom_code") for r in doc.line_resolved[:3]] == ["EA", "BX", "BX"]  # EACH / Box aliases
    assert doc.line_resolved[0]["expected_price"] == "0.38"  # contract price wins over list
    assert doc.line_resolved[1]["expected_price"] == "16.50"  # list price fallback


def test_reviewer_fixes_then_approves(pipeline, handler, samples, tenant):
    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    [job] = pipeline.process_file(samples / "po_midwest_clean.pdf", sender="dana@midwestindustrial.com")

    d = job.document.model_dump(mode="json")
    d["lines"][2]["unit_price"]["value"] = 11.50  # rep confirms contract price
    d["lines"] = d["lines"][:3]  # rep removes the unknown item (to be quoted separately)
    job = pipeline.update_document(job.id, {"header": d["header"], "lines": d["lines"]})
    assert not job.has_errors, [f.message for f in job.flags]

    job = pipeline.approve(job.id)
    assert job.status == "exported"
    rows = _csv(job.outputs[0])
    assert len(rows) == 3
    assert {r["CUSTOMER_NO"] for r in rows} == {"C10045"}
    assert rows[0]["SHIP_TO_NO"] == "ST02"
    assert [r["ITEM_NO"] for r in rows] == ["HX-1420-ZP", "NT-1420-SS", "GL-NIT-L"]
    assert rows[0]["PO_DATE"] == "11/10/2026"
    assert rows[0]["FREIGHT_TERMS"] == "3RD"
    assert rows[0]["CARRIER_ACCT"] == "8X4V22"
    assert rows[2]["UNIT_PRICE"] == "11.5000"
    assert "\n" not in rows[0]["SHIP_INSTR"]
    assert job.outputs[0].endswith(f"SO_C10045_4500-7781_{job.id}.csv")
    # CRLF line endings as configured; no partial files left behind
    raw = open(job.outputs[0], "rb").read()
    assert b"\r\n" in raw
    assert not list((tenant / "out" / "erp_import" / ".tmp").iterdir())


def test_fax_with_cover_sheet_and_upside_down_scan(pipeline, handler, samples, tenant):
    handler.extracts.append(copy.deepcopy(GREATLAKES_EXTRACT))
    [job] = pipeline.process_file(samples / "po_greatlakes_fax.pdf", sender="purchasing@glfab.com")

    assert [t for t, _ in handler.seen][:2] == ["triage", "extract"]  # triage also settles the type
    assert [p.role for p in job.pages] == ["cover_sheet", "order_content"]
    assert job.pages[1].rotation == 180
    # extraction received only the PO page, rotated upright
    extract_content = next(c for t, c in handler.seen if t == "extract")
    import base64

    sent = base64.b64decode(next(b for b in extract_content if b["type"] == "document")["source"]["data"])
    reader = PdfReader(io.BytesIO(sent))
    assert len(reader.pages) == 1 and reader.pages[0].rotation == 180

    # warnings only (low confidence buyer, "ASAP" date, ship-to via AI) -> exported with flags
    assert job.status == "exported", [(f.code, f.message) for f in job.flags]
    assert job.document.resolved["customer_id"] == "C10078"
    assert job.document.resolved["ship_to_id"] == "ST02"
    rows = _csv(job.outputs[0])
    assert rows[0]["ITEM_NO"] == "HX-1420-ZP" and rows[0]["UOM"] == "BX"
    assert "low_confidence" in rows[0]["REVIEW_FLAGS"]
    sidecar = json.loads((tenant / "out" / "erp_import" / f"SO_C10078_GL-20931_{job.id}.flags.json").read_text())
    assert any(f["code"] == "extractor_note" for f in sidecar["flags"])


def test_duplicate_po_and_same_file_dedupe(pipeline, handler, samples):
    handler.extracts += [copy.deepcopy(GREATLAKES_EXTRACT), copy.deepcopy(GREATLAKES_EXTRACT)]
    [first] = pipeline.process_file(samples / "po_greatlakes_fax.pdf", sender="purchasing@glfab.com")
    assert first.status == "exported"
    # identical bytes again -> skipped entirely
    assert pipeline.process_file(samples / "po_greatlakes_fax.pdf") == []
    # same PO number in a different file (re-sent PO) -> duplicate flagged and held
    [again] = pipeline.process_file(samples / "po_midwest_clean.pdf", sender="purchasing@glfab.com")
    assert again.status == "needs_review"
    assert any(f.code == "duplicate_po" for f in again.flags)


def test_tiff_fax_is_converted(samples):
    from intakeflow.models import Attachment

    att = Attachment(filename="po_summit_fax.tiff", content_type="image/tiff",
                     data=(samples / "po_summit_fax.tiff").read_bytes())
    assert pdfu.is_supported(att)
    pdf = pdfu.to_pdf(att)
    assert pdfu.page_count(pdf) == 1
    assert not pdfu.inspect_pages(pdf)[0].has_text_layer


def test_folder_connector_and_marking(pipeline, handler, samples, tenant):
    import shutil

    from intakeflow.connectors import build_connectors

    inbox = tenant / "inbox"
    inbox.mkdir(exist_ok=True)
    shutil.copy(samples / "po_greatlakes_fax.pdf", inbox)
    pipeline.connectors = build_connectors(pipeline.cfg)
    handler.extracts.append(copy.deepcopy(GREATLAKES_EXTRACT))
    jobs = pipeline.poll_once()
    assert [j.status for j in jobs] == ["exported"]
    assert not (inbox / "po_greatlakes_fax.pdf").exists()
    assert (tenant / "inbox_done" / "processed" / "po_greatlakes_fax.pdf").exists()


def test_eml_parsing():
    from email.message import EmailMessage

    from intakeflow.connectors import parse_eml

    m = EmailMessage()
    m["From"] = "Buyer <buyer@glfab.com>"
    m["Subject"] = "PO GL-20931"
    m["Date"] = "Mon, 09 Nov 2026 10:00:00 -0500"
    m.set_content("Please see attached PO. Ship ASAP.")
    m.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="PO.pdf")
    m.add_attachment(b"\x89PNG", maintype="image", subtype="png", filename="logo.png")
    msg = parse_eml(m.as_bytes(), "imap", "42")
    assert msg.subject == "PO GL-20931" and "Ship ASAP" in msg.body
    assert [a.filename for a in msg.attachments] == ["PO.pdf", "logo.png"]


def test_third_party_freight_requires_account(pipeline, handler, samples):
    ext = copy.deepcopy(GREATLAKES_EXTRACT)
    ext["header"]["freight_terms"]["value"] = "third_party"
    handler.extracts.append(ext)
    [job] = pipeline.process_file(samples / "po_greatlakes_fax.pdf", sender="purchasing@glfab.com")
    assert any(f.code == "third_party_needs_account" and f.severity == "error" for f in job.flags)
    assert job.status == "needs_review"
    assert not any(f.severity == "info" and "could not be evaluated" in f.message for f in job.flags)


def test_unresolved_item_does_not_cascade_flags(pipeline, handler, samples):
    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    [job] = pipeline.process_file(samples / "po_midwest_clean.pdf", sender="dana@midwestindustrial.com")
    line4 = [f.code for f in job.flags if f.field and f.field.startswith("lines[3]")]
    assert line4 == ["item_not_found"]


def test_description_only_line_goes_to_ai_tiebreak(pipeline, handler, samples):
    from conftest import line

    ext = copy.deepcopy(GREATLAKES_EXTRACT)
    ext["line_items"] = [line(None, None, "2in silver duct tape", 2, "ROLL", 7.25)]
    handler.extracts.append(ext)
    [job] = pipeline.process_file(samples / "po_greatlakes_fax.pdf", sender="purchasing@glfab.com")
    assert "match" in [t for t, _ in handler.seen]
    assert job.document.line_resolved[0]["item_number"] == "TP-DUCT-48"
    assert any(f.code == "item_ai_match" and f.severity == "warning" for f in job.flags)
    # the model saw the shortlisted ERP records, not the whole table
    match_prompt = next(c for t, c in handler.seen if t == "match")[0]["text"]
    assert "TP-DUCT-48" in match_prompt and "NT-1420-SS" not in match_prompt
