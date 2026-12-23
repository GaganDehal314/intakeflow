"""Splitting files, packets, and the checks of each document pack."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import ROOT, make_pipeline, summit_order, text_pdf

from intakeflow.config import load_config
from intakeflow.models import Attachment, InboundMessage

TEXT = "a page with enough words on it to count as a text layer, page {}"


def message(*files: tuple[str, bytes], **kw) -> InboundMessage:
    return InboundMessage(source="upload", message_id="m1", attachments=[
        Attachment(filename=n, content_type="application/pdf", data=d) for n, d in files], **kw)


def codes(job) -> set[str]:
    return {f.code for f in job.flags if f.severity != "info"}


def test_a_batch_scan_becomes_one_job_per_invoice(tmp_path, script):
    script.add("vendor_invoice", {"invoice_number": "88304", "invoice_date": "2026-11-24", "vendor_name": "Allied Steel Distributors Inc",
                                  "remit_to": {"line1": "900 Foundry Rd", "city": "Gary", "state": "IN", "postal_code": "46402"},
                                  "po_number": "4500012", "total_due": 6187.5},
               [{"vendor_item_number": "RM-STL-16GA", "description": "Cold rolled steel sheet 16ga", "quantity": 150, "unit_price": 41.25, "amount": 6187.5}])
    script.add("vendor_invoice", {"invoice_number": "X-1", "invoice_date": "2026-12-01", "vendor_name": "Nobody We Know", "total_due": 10},
               [{"description": "thing", "quantity": 1, "unit_price": 10, "amount": 10}])
    script.pages = [{"role": "cover_sheet", "document_type": "none"}, {"starts_document": True}, {}, {"starts_document": True},
                    {"role": "other_document", "document_type": "none"}]
    p = make_pipeline(tmp_path, "invoice", script)
    jobs = p.process_message(message(("batch.pdf", text_pdf(*[TEXT.format(i) for i in range(5)]))))

    assert [[pg.index for pg in j.pages] for j in jobs] == [[0, 1, 2], [3]]
    assert [j.meta["part"]["number"] for j in jobs] == [1, 2]
    assert jobs[0].packet_id == jobs[1].packet_id
    assert jobs[0].status == "exported" and jobs[1].status == "needs_review"
    assert "vendor_not_found" in codes(jobs[1])
    assert "classify" not in script.calls  # reading the pages already settled the type


def test_supplier_confirmation_changes_are_caught(tmp_path, script):
    script.add("order_acknowledgement", {"po_number": "P-70115", "supplier_name": "Kestrel Bearings", "acknowledgement_number": "K1"}, [
        {"buyer_item_number": "BRG-6205-2RS", "quantity": 400, "unit_price": 4.05, "promised_date": "2027-02-05"},
        {"buyer_item_number": "BRG-6308-ZZ", "quantity": 100, "unit_price": 11.40, "promised_date": "2027-03-01"}])
    [job] = make_pipeline(tmp_path, "order_acknowledgement", script).process_message(message(("ack.pdf", text_pdf(TEXT))))
    where = {(f.code, f.field) for f in job.flags if f.severity != "info"}
    assert ("price_changed", "lines[0].unit_price") in where
    assert ("quantity_changed", "lines[1].quantity") in where
    assert ("line_date_late", "lines[1].promised_date") in where
    assert "po_line_missing" in codes(job)  # the V-belt line is not on the confirmation
    assert job.status == "needs_review"


INVOICE = {"invoice_number": "BW-1", "invoice_date": "2026-11-20", "seller_name": "Ningbo", "buyer_name": "Harborline Home Goods, Inc.",
           "currency": "USD", "total_amount": 7440}
LAMP = {"part_number": "HL-LMP-220", "description": "lamp", "hts_code": "9405.21", "country_of_origin": "P.R. China",
        "quantity": 600, "unit_value": 12.4, "line_value": 7440}


def packet(tmp_path, script, bl_weight=1050.0, pl_quantity=600, **lamp):
    script.add("commercial_invoice", INVOICE, [{**LAMP, **lamp}])
    script.add("packing_list", {"invoice_number": "BW-1", "total_packages": 100, "gross_weight": 1050}, [{"part_number": "HL-LMP-220", "quantity": pl_quantity}])
    script.add("bill_of_lading", {"bl_number": "M1", "total_packages": 100, "gross_weight": bl_weight}, [{"container_number": "MPLU 482913-1"}])
    script.pages = [{"document_type": t, "starts_document": True} for t in ("commercial_invoice", "packing_list", "bill_of_lading")]
    p = make_pipeline(tmp_path, "import_entry", script)
    return p, p.process_message(message(("packet.pdf", text_pdf(*[TEXT.format(i) for i in range(3)]))))


def test_import_packet_that_agrees_goes_through(tmp_path, script):
    _, jobs = packet(tmp_path, script)
    assert [j.status for j in jobs] == ["exported"] * 3
    assert jobs[0].document.line_resolved[0]["country_code"] == "CN"


def test_import_packet_disagreements(tmp_path, script):
    _, (ci, pl, bl) = packet(tmp_path, script, bl_weight=1350.0, pl_quantity=500)
    assert "quantity_vs_packing_list" in codes(ci)
    assert "weight_vs_bill_of_lading" in codes(pl) and "packages_vs_bill_of_lading" not in codes(pl)


def test_correcting_one_document_settles_its_companion(tmp_path, script):
    p, (ci, pl, bl) = packet(tmp_path, script, pl_quantity=500)
    assert "quantity_vs_packing_list" in codes(ci)
    lines = [{k: v.model_dump() for k, v in ln.items()} for ln in pl.document.lines]
    lines[0]["quantity"]["value"] = 600
    p.update_document(pl.id, {"lines": lines}, "ana")
    assert "quantity_vs_packing_list" not in codes(p.jobs.get(ci.id))


@pytest.mark.parametrize("printed,flagged", [("9405.21", False), ("9405.21.6010", False), ("9405.21.8000", True), ("9405.99", True)])
def test_printed_duty_code_must_agree_with_the_library(tmp_path, script, printed, flagged):
    _, jobs = packet(tmp_path, script, hts_code=printed)
    assert ("hts_differs_from_library" in codes(jobs[0])) is flagged


def test_insurance_certificate_against_requirements(tmp_path, script):
    script.add("insurance_certificate", {"insured_name": "Clearview Window Cleaning Co", "certificate_date": "2026-12-01", "certificate_holder": "Us"}, [
        {"coverage": "general_liability", "policy_number": "G1", "effective_date": "2025-11-01", "expiration_date": "2026-11-01",
         "each_occurrence_limit": 500000, "aggregate_limit": 2000000, "additional_insured": False, "waiver_of_subrogation": False}])
    [job] = make_pipeline(tmp_path, "insurance_certificate", script).process_message(message(("coi.pdf", text_pdf(TEXT))))
    assert codes(job) == {"policy_expired", "limit_too_low", "additional_insured_missing", "coverage_missing"}


def test_freight_bill_against_quote(tmp_path, script):
    script.add("freight_invoice", {"pro_number": "77", "bol_number": "BOL-448133", "carrier_name": "Plainsway LTL", "invoice_date": "2026-12-11",
                                   "weight_lb": 1240, "total_due": 421.45},
               [{"charge_type": "linehaul", "amount": 262.10}, {"charge_type": "fuel", "amount": 56.35},
                {"charge_type": "reweigh", "amount": 28}, {"charge_type": "detention", "amount": 75}])
    [job] = make_pipeline(tmp_path, "freight_invoice", script).process_message(message(("bill.pdf", text_pdf(TEXT))))
    assert codes(job) == {"over_quote", "weight_changed", "accessorial_not_approved"}


@pytest.mark.parametrize("discount,amount,flagged", [(None, 100.0, False), (10, 90.0, False), (None, 90.0, True), (10, 100.0, True)])
def test_invoice_line_discounts(tmp_path, script, discount, amount, flagged):
    script.add("vendor_invoice", {"invoice_number": "1", "invoice_date": "2026-12-01", "vendor_name": "Precision Coatings LLC", "total_due": amount},
               [{"description": "Powder coating", "quantity": 10, "unit_price": 10, "discount_pct": discount, "amount": amount}])
    [job] = make_pipeline(tmp_path, "invoice", script).process_message(message(("i.pdf", text_pdf(TEXT))))
    assert ("line_amount_mismatch" in codes(job)) is flagged


def test_second_reading_flags_disagreement(tmp_path, script):
    summit_order(script)
    script.verify = {"header": {"po_number": "S-7"}, "line_items": [{"quantity": 12, "unit_price": 38.0, "uom": "BX"}]}
    p = make_pipeline(tmp_path, "purchase_order", script, lambda c: c.setdefault("agents", {}).update(verify="always"))
    [job] = p.process_message(message(("po.pdf", text_pdf(TEXT)), sender="jake@summithw.com"))
    flags = {f.field: f.message for f in job.flags if f.code == "readings_differ"}
    assert flags["header.po_number"] == "Two readings differ: 'S-1' and 'S-7'"


@pytest.mark.parametrize("path", sorted((ROOT / "src/intakeflow/templates").glob("*/config.yaml")), ids=lambda p: p.parent.name)
def test_every_template_loads_with_its_reference_data(path: Path):
    from intakeflow.reference import ReferenceStore

    cfg = load_config(path)
    refs = ReferenceStore(cfg)
    refs.load()
    assert all(refs.stats().values())
    for m in cfg.reference.matchers:
        for s in m.strategies:
            have = set(refs.table(s.table)[0])
            used = {c for k in s.keys for c in k.columns} | set(s.scope) | set(s.set.values())
            assert used <= have, f"{m.name}/{s.name}"
