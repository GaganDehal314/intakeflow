"""What reviewers do: corrections, choosing records, teaching, approving, and the figures that come out."""

from __future__ import annotations

import pytest
from conftest import Script, make_pipeline, summit_order, text_pdf

from intakeflow import stats
from intakeflow.orchestrator import Conflict

TEXT = "a page with enough words on it to count as a text layer"


def send(p, script: Script, number: str, **line):
    summit_order(script, number, **line)
    pid = p.enqueue_files([(f"{number}.pdf", text_pdf(f"{TEXT} {number}"))], sender="jake@summithw.com")
    p.process_next()
    [job] = p.jobs.packet_jobs(pid)
    return job


@pytest.fixture
def p(tmp_path, script):
    return make_pipeline(tmp_path, "purchase_order", script)


UNKNOWN = dict(vendor_item_number="SUM-BOLT-9", description="zinc thing")


def test_teach_once_then_undo(p, script):
    job = send(p, script, "S-1", **UNKNOWN)
    assert job.status == "needs_review"
    opts = p.match_options(job.id, "lines[0].item", "hex bolt 1/4")
    assert opts["remember"]["value"] == "SUM-BOLT-9"
    row = next(r["id"] for r in opts["rows"] if r["record"]["item_number"] == "HX-1420-ZP")
    job = p.choose_match(job.id, "lines[0].item", row, remember=True, actor="ana@x.com")
    assert job.document.line_resolved[0]["item_number"] == "HX-1420-ZP" and not job.has_errors
    assert p.approve(job.id, "ana@x.com").status == "exported"

    second = send(p, script, "S-2", **UNKNOWN)
    assert second.status == "exported"
    assert "ana@x.com" in second.document.match_details["lines[0].item"]["reason"]
    [taught] = p.jobs.list_learned()
    assert taught["uses"] == 1

    p.jobs.forget(taught["id"])
    assert send(p, script, "S-3", **UNKNOWN).status == "needs_review"


def test_choice_without_remember_is_for_this_document_only(p, script):
    job = send(p, script, "S-1", **UNKNOWN)
    row = p.match_options(job.id, "lines[0].item", "hex bolt 1/4")["rows"][0]["id"]
    p.choose_match(job.id, "lines[0].item", row)
    assert not p.jobs.list_learned()
    assert send(p, script, "S-2", **UNKNOWN).status == "needs_review"


def test_a_choice_survives_later_edits(p, script):
    job = send(p, script, "S-1", **UNKNOWN)
    row = p.match_options(job.id, "lines[0].item", "hex bolt 1/4")["rows"][0]["id"]
    p.choose_match(job.id, "lines[0].item", row)
    header = {k: v.model_dump() for k, v in job.document.header.items()}
    header["po_number"]["value"] = "S-1A"
    job = p.update_document(job.id, {"header": header})
    assert job.document.line_resolved[0]["item_number"] == "HX-1420-ZP"
    assert job.corrections == ["header.po_number"]


def test_a_learned_match_never_silently_overrides_the_erp(p, script):
    from intakeflow.agents.matching import alias_value

    job = send(p, script, "S-1", **UNKNOWN)
    rows = p.match_options(job.id, "lines[0].item", "")["rows"]
    wrong = next(r["id"] for r in rows if r["record"]["item_number"] == "NT-1420-SS")
    scope = p.jobs.list_learned
    p.choose_match(job.id, "lines[0].item", wrong, remember=True)
    [taught] = scope()
    p.jobs.learn("item", "line.vendor_item_number", alias_value("HX-1420-ZP"), taught["scope"],
                 {"table": taught["table"], "row": wrong, "by": "ana"})
    job = send(p, script, "S-2")
    assert job.document.match_details["lines[0].item"]["method"] == "learned"
    assert any(f.code == "item_learned_conflict" for f in job.flags)


def test_two_people_editing_at_once(p, script):
    job = send(p, script, "S-1", unit_price=99.0)
    seen = job.updated_at.isoformat()
    p.update_document(job.id, {"notes": "first"}, "ana", version=seen)
    with pytest.raises(Conflict, match="Someone else"):
        p.update_document(job.id, {"notes": "second"}, "bo", version=seen)


def test_approving_with_errors_is_a_decision(p, script):
    job = send(p, script, "S-1", unit_price=99.0)
    with pytest.raises(Conflict, match="1 problem still open"):
        p.approve(job.id)
    assert p.approve(job.id, accept_errors=True).status == "exported"
    with pytest.raises(Conflict, match="already exported"):
        p.approve(job.id, accept_errors=True)


def test_same_order_number_twice_is_held(p, script):
    assert send(p, script, "S-1").status == "exported"
    dup = send(p, script, "S-1", quantity=13)
    assert dup.status == "needs_review" and any(f.code == "duplicate_po" for f in dup.flags)


def test_reject_then_reopen(p, script):
    job = send(p, script, "S-1", unit_price=99.0)
    assert p.reject(job.id, "sent twice", "ana").status == "rejected"
    with pytest.raises(Conflict):
        p.approve(job.id, accept_errors=True)
    lines = [{k: v.model_dump() for k, v in ln.items()} for ln in job.document.lines]
    lines[0]["unit_price"]["value"] = 38
    assert p.update_document(job.id, {"lines": lines}).status == "needs_review"
    assert p.approve(job.id).status == "exported"


def test_dashboard_figures(p, script):
    send(p, script, "S-1")
    held = send(p, script, "S-2", unit_price=99.0)
    lines = [{k: v.model_dump() for k, v in ln.items()} for ln in held.document.lines]
    lines[0]["unit_price"]["value"] = 38
    p.update_document(held.id, {"lines": lines})
    p.approve(held.id)
    send(p, script, "S-3", unit_price=99.0)
    from datetime import timedelta

    from intakeflow.models import utcnow

    s = stats.summarize(p.jobs.since(utcnow() - timedelta(days=7)), p.cfg, 7)
    assert (s["documents"], s["exported"], s["straight_through"], s["exported_after_edits"], s["waiting"]) == (3, 2, 1, 1, 1)
    assert s["minutes_saved"] == 6
    assert s["corrected_fields"] == [{"document_type": "purchase_order", "field": "unit_price", "count": 1}]
    assert sum(sum(v for k, v in d.items() if k != "date") for d in s["by_day"]) == 3 and len(s["by_day"]) == 7
    assert s["held_for"][0] == {"code": "price_mismatch", "count": 2}  # also the one that was fixed


def test_notes_from_the_model_point_at_our_fields():
    from intakeflow.agents.extraction import _field_path
    from intakeflow.models import ExtractedDocument, FieldValue

    doc = ExtractedDocument(document_type="x", header={"po_date": FieldValue()}, lines=[{"quantity": FieldValue()}])
    got = [_field_path(x, doc) for x in ("line_items[0].quantity", "header.po_date", "po_date", "line_items", "line_items[7].quantity", None)]
    assert got == ["lines[0].quantity", "header.po_date", "header.po_date", None, None, None]
