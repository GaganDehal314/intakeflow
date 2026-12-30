"""The company's own instructions, a reviewer's feedback, and the new reading that follows."""

from __future__ import annotations

import pytest
from conftest import BOLT, SUMMIT_PO, Script, make_pipeline, summit_order, text_pdf
from fastapi.testclient import TestClient

from intakeflow import instructions as ins
from intakeflow.api import create_app
from intakeflow.config import AgentsConfig
from intakeflow.llm import LLMError
from intakeflow.orchestrator import Conflict

TEXT = "a page with enough words on it to count as a text layer"
H = {"X-Requested-With": "intakeflow"}
APPROVE_ALL = lambda c: c.setdefault("review", {}).update(approve_every_document=True)  # noqa: E731


def send(p, script: Script, number: str, **line):
    summit_order(script, number, **line)
    pid = p.enqueue_files([(f"{number}.pdf", text_pdf(f"{TEXT} {number}"))], sender="jake@summithw.com")
    p.process_next()
    [job] = p.jobs.packet_jobs(pid)
    return job


@pytest.fixture
def p(tmp_path, script):
    return make_pipeline(tmp_path, "purchase_order", script, APPROVE_ALL)


@pytest.fixture
def client(p):
    with TestClient(create_app(p, start_workers=False), base_url="http://localhost", headers=H) as c:
        yield c


def put(client, name, text, based_on=0, status=200):
    r = client.put(f"/api/instructions/{name}", json={"text": text, "based_on": based_on})
    assert r.status_code == status, r.text
    return r.json()


# ---------------------------------------------------------------- the files


def test_nothing_written_leaves_the_prompts_as_they_were(p, script):
    send(p, script, "S-1")
    assert not any("OWN INSTRUCTIONS" in system for _, system, _ in script.seen)


def test_the_next_document_is_read_with_what_was_written(p, script, client):
    put(client, "company-context.md", "# Company context\nWe are Example Manufacturing, the supplier.\n<!-- a hint for the writer -->")
    put(client, "field-rules.md", "# Field rules\n## PO Number\nLeave out the prefix {PO}.")
    job = send(p, script, "S-1")
    systems = {task: system for task, system, _ in script.seen}
    assert "We are Example Manufacturing" in systems["extract"] and "Leave out the prefix {PO}." in systems["extract"]
    assert "a hint for the writer" not in systems["extract"]
    assert "We are Example Manufacturing" in systems["classify"] and "prefix" not in systems["classify"]
    assert job.meta["instructions"] == {"company-context.md": 1, "field-rules.md": 1}


def test_starters_have_no_effect_until_something_is_written(client, p):
    d = client.get("/api/instructions").json()
    assert [s["name"] for s in d["starters"]] == ["company-context.md", "field-rules.md"]
    for s in d["starters"]:
        put(client, s["name"], s["text"])
    assert not p.jobs.instructions()
    assert [f["in_use"] for f in client.get("/api/instructions").json()["files"]] == [False, False]


def test_versions_conflicts_and_restoring(client, p):
    assert put(client, "field-rules.md", "one")["version"] == 1
    assert put(client, "field-rules.md", "two", 1)["version"] == 2
    assert put(client, "field-rules.md", "two", 2)["changed"] is False
    assert "Someone else changed" in put(client, "field-rules.md", "mine", 1, status=409)["detail"]
    put(client, "field-rules.md", "again new", 0, status=409)
    assert client.delete("/api/instructions/field-rules.md?based_on=2").status_code == 200
    assert not p.jobs.instructions() and client.get("/api/instructions/field-rules.md").status_code == 404
    assert [v["text"] for v in client.get("/api/instructions/field-rules.md/versions").json()] == ["", "two", "one"]
    assert put(client, "field-rules.md", "one")["version"] == 4  # numbers are never used twice
    r = client.get("/api/instructions/field-rules.md")
    assert r.text == "one" and r.headers["content-type"].startswith("text/markdown")


def test_names_and_sizes(client):
    assert put(client, "Shipping Rules", "x")["name"] == "shipping-rules.md"
    for bad in ("..%2Fx", "a.txt.md", "%C3%A9.md"):
        assert client.put(f"/api/instructions/{bad}", json={"text": "x"}).status_code in (400, 404, 405)
    assert "limit" in put(client, "field-rules.md", "x" * (ins.MAX_CHARS + 1), status=400)["detail"]
    assert "not closed" in put(client, "field-rules.md", "<!-- open\nrule", status=400)["detail"]
    for i in range(ins.MAX_FILES - 1):
        put(client, f"f{i}.md", "x")
    put(client, "one-more.md", "x", status=400)


def test_headings_say_what_they_are_about(p):
    text = "# Field rules\n## P.O. No.\nx\n## Unit price ##\ny\n## purchase order\nz\n## Holidays\nw\n<!--\n## uom\n-->"
    got = [(h["about"], h["name"]) for h in ins.headings(text, p.cfg)]
    assert got == [("field", "po_number"), ("field", "unit_price"), ("field", "po_number"), ("general", None)]


def test_a_rule_goes_under_its_heading(p):
    cfg = p.cfg
    text = ins.add_rule(ins.STARTERS[ins.FIELDS], "po_number", "Take the second number.", cfg)
    assert text.endswith("-->\n\n## po_number\n- Take the second number.\n")  # not under the example inside the hint
    text = ins.add_rule(text, None, "Dates are day first.", cfg)
    text = ins.add_rule(text, "po_number", "Leave out\n# spaces <!--", cfg)
    assert "- Take the second number.\n- Leave out\n  spaces\n\n## All documents\n- Dates are day first.\n" in text
    text = ins.add_rule(text, None, "And another.", cfg)
    assert text.endswith("- Dates are day first.\n- And another.\n")
    assert ins.clean_text(text) == text


def test_only_an_administrator_writes(p):
    app = create_app(p, local_only=False, start_workers=False)
    auth = app.state.auth
    auth.create_user("ana@acme.com", "Ana", "admin", "correct horse battery")
    _, key = auth.create_key("script", "reviewer", "ana")
    with TestClient(app, base_url="http://localhost") as c:
        assert c.get("/api/instructions").status_code == 401
        c.headers["Authorization"] = f"Bearer {key}"
        assert c.get("/api/instructions").status_code == 200
        assert c.put("/api/instructions/x.md", json={"text": "x"}).status_code == 403


# ---------------------------------------------------------------- feedback and reading again


def ask(client, job, *points, status=202, **extra):
    r = client.post(f"/api/jobs/{job.id}/feedback", json={"points": list(points), **extra})
    assert r.status_code == status, r.text
    return r.json()


def test_feedback_is_answered_and_the_document_read_again(p, script, client):
    job = send(p, script, "S-1")
    assert job.status == "needs_review" and not job.has_errors  # nothing wrong, but a person approves everything
    assert ask(client, job, {"text": "The number is S-9, see the stamp", "field": "header.po_number"})["status"] == "processing"
    listing = client.get("/api/jobs").json()
    assert listing["processing"][0]["again"] and listing["processing"][0]["files"] == ["S-1.pdf"]
    ask(client, job, {"text": "twice"}, status=409)
    assert client.post(f"/api/jobs/{job.id}/approve", json={}).status_code == 409

    summit_order(script, "S-9", quantity=20)
    script.answers = [{"point": 1, "followed": True, "answer": "I now report S-9 from the stamp."}]
    assert p.process_next()
    request = script.seen[-1][2]
    assert "1. [header.po_number] The number is S-9, see the stamp" in request and '"po_number": "S-1"' in request

    d = client.get(f"/api/jobs/{job.id}").json()
    assert d["status"] == "needs_review" and d["document"]["header"]["po_number"]["value"] == "S-9"
    [f] = d["feedback"]
    assert (f["status"], f["followed"], f["answer"]) == ("done", True, "I now report S-9 from the stamp.")
    assert d["meta"]["last_reading"]["changes"] == [{"field": "header.po_number", "before": "S-1", "after": "S-9"},
                                                    {"field": "lines[0].quantity", "before": 12, "after": 20}]
    assert client.post(f"/api/jobs/{job.id}/approve", json={}).json()["status"] == "exported"
    s = client.get("/api/stats").json()
    assert s["straight_through"] == 0 and s["right_first_time"] == 0 and s["feedback"] == {"points": 1, "followed": 1, "kept_as_rules": 0}


def test_a_second_round_keeps_the_first(p, script, client):
    job = send(p, script, "S-1")
    for n, said in ((1, "first point"), (2, "second point")):
        ask(client, job, {"text": said})
        summit_order(script, "S-1")
        script.answers = [{"point": i + 1, "followed": True, "answer": "ok"} for i in range(n)]
        p.process_next()
    assert "1. first point\n2. second point" in script.seen[-1][2]
    assert [f.status for f in p.jobs.get(job.id).feedback] == ["done", "done"]


def test_a_failed_reading_keeps_the_earlier_one(p, script, client):
    job = send(p, script, "S-1")
    ask(client, job, {"text": "look again"})
    script.fail = LLMError("the model cannot be reached", retryable=True)
    p.process_next()
    now = p.jobs.get(job.id)
    assert now.status == "needs_review" and now.document.header["po_number"].value == "S-1" and "retry" not in now.meta
    assert now.feedback[0].status == "failed" and "cannot be reached" in now.feedback[0].error
    script.fail = None
    ask(client, now)  # asking again sends the open point along
    summit_order(script, "S-1")
    p.process_next()
    assert "look again" in script.seen[-1][2] and p.jobs.get(job.id).feedback[0].status == "done"
    assert p.jobs.get(job.id).feedback[0].followed is None  # no answer came: shown as such, not as followed


def test_values_typed_by_a_person_survive(p, script, client):
    job = send(p, script, "S-1")
    doc = job.document.model_dump()
    doc["header"]["buyer_name"] = {"value": "Ana", "confidence": 1}
    doc["header"]["payment_terms"] = {"value": "Net 10", "confidence": 1}
    doc["lines"][0]["quantity"] = {"value": 13, "confidence": 1}
    job = p.update_document(job.id, {"header": doc["header"], "lines": doc["lines"]})
    ask(client, job, {"text": "terms are at the bottom", "field": "header.payment_terms"})
    script.add("purchase_order", {**SUMMIT_PO, "payment_terms": "Net 45"}, [dict(BOLT)])
    p.process_next()
    now = p.jobs.get(job.id)
    assert now.document.header["buyer_name"].value == "Ana" and now.document.lines[0]["quantity"].value == 13
    assert now.document.header["payment_terms"].value == "Net 45"  # the new point is about this field
    assert set(now.corrections) == {"header.buyer_name", "lines[0].quantity"}


def test_a_document_nobody_wanted_can_be_named(tmp_path, client, p, script):
    script.type = "none"
    pid = p.enqueue_files([("x.pdf", text_pdf(TEXT))])
    p.process_next()
    [job] = p.jobs.packet_jobs(pid)
    assert job.status == "ignored"
    ask(client, job, document_type="nonsense", status=409)
    ask(client, job, {"text": "this is an order"}, document_type="purchase_order")
    summit_order(script, "S-1")
    p.process_next()
    assert p.jobs.get(job.id).status == "needs_review" and p.jobs.get(job.id).document_type == "purchase_order"


def test_an_unnamed_document_starts_from_the_beginning(p, script, client):
    script.fail = LLMError("down", retryable=True)
    pid = p.enqueue_files([("x.pdf", text_pdf(TEXT))])
    p.process_next()
    [job] = p.jobs.packet_jobs(pid)
    assert job.status == "failed" and job.document_type is None
    script.fail = None
    summit_order(script, "S-1")
    ask(client, job)
    p.process_next()
    assert [j.status for j in p.jobs.packet_jobs(pid)] == ["needs_review"]


def test_a_point_becomes_a_rule_for_every_document(p, script, client):
    first, second = send(p, script, "S-1"), send(p, script, "S-2")
    ask(client, first, {"text": "Leave out the dash", "field": "header.po_number"})
    summit_order(script, "S1")
    p.process_next()
    fid = p.jobs.get(first.id).feedback[0].id
    url = f"/api/jobs/{first.id}/feedback/{fid}/rule"
    assert client.post(url, json={"text": "Leave out dashes.", "field": "po_number"}).json() == {"file": "field-rules.md", "version": 1}
    assert client.post(url, json={"text": "again"}).status_code == 409
    assert p.jobs.get(first.id).feedback[0].rule["version"] == 1
    d = client.get("/api/instructions").json()
    assert "## po_number\n- Leave out dashes." in d["files"][0]["text"] and d["outdated"] == 2

    summit_order(script, "S2")
    summit_order(script, "S1")
    assert client.post("/api/instructions/apply").json() == {"queued": 2}
    while p.process_next():
        pass
    assert "Leave out dashes." in script.seen[-1][1]
    assert {p.jobs.get(j.id).status for j in (first, second)} == {"needs_review"} and not p.outdated()


def test_an_interrupted_new_reading_is_picked_up(p, script, client):
    job = send(p, script, "S-1")
    ask(client, job, {"text": "again"})
    p.jobs.claim_packet()  # and the server stops here
    p.jobs.requeue_interrupted()
    assert p.jobs.fail_stale() == 0
    summit_order(script, "S-1")
    p.process_next()
    assert p.jobs.get(job.id).feedback[0].status == "done"


def test_a_reading_that_keeps_crashing_gives_the_document_back(p, script, client):
    job = send(p, script, "S-1")
    ask(client, job, {"text": "again"})
    for _ in range(3):
        assert p.jobs.claim_packet()
        p.jobs.requeue_interrupted()
    assert p.jobs.claim_packet() is None
    now = p.jobs.get(job.id)
    assert now.status == "needs_review" and now.feedback[0].status == "failed"


def test_an_order_in_the_erp_is_not_read_again(p, script, client):
    from intakeflow.models import Delivery

    job = send(p, script, "S-1")
    job.status, job.deliveries = "exported", [Delivery(destination="NetSuite", type="netsuite", status="delivered", external_id="7")]
    p.jobs.save(job)
    with pytest.raises(Conflict, match="already exists"):
        p.ask_again(job.id, [{"text": "x"}])


# ---------------------------------------------------------------- economy reading and the daily limit


def test_code_only_readings_make_way_for_instructions(tmp_path, script, monkeypatch):
    from intakeflow import einvoice

    p = make_pipeline(tmp_path, "purchase_order", script, lambda c: c.setdefault("agents", {}).update(reading="economy"))
    looked = []
    monkeypatch.setattr(einvoice, "embedded_xml", lambda data: looked.append(1))
    p.jobs.save_instruction("field-rules.md", "## po_number\nNo dashes", "ana", 0)
    send(p, script, "S-1")  # the script knows no 'read' task, so this falls back to the full reading
    task, system, _ = next(x for x in script.seen if x[0] == "read")
    assert "No dashes" in system and not looked


def test_the_daily_limit_holds_new_documents_back(tmp_path, script, client, p):
    p.cfg.agents.daily_limit_usd = 1.0
    p.jobs.add_spend(p._day(), 0.4)
    assert send(p, script, "S-1").status == "needs_review"
    p.jobs.add_spend(p._day(), 0.7)
    p.enqueue_files([("S-2.pdf", text_pdf(f"{TEXT} S-2"))])
    assert p.process_next() is False and p.poll_once() == []
    d = client.get("/api/jobs").json()
    assert d["budget"]["reached"] and d["processing"][0]["status"] == "queued"
    p.cfg.agents.daily_limit_usd = 5.0
    summit_order(script, "S-2")
    assert p.process_next()


def test_the_cost_of_every_reading_is_counted(p, script):
    from intakeflow.llm import Usage

    u = Usage()
    u.add("extract", {"input_tokens": 1_000_000}, "claude-opus-5-5")
    p._spend(u)
    p._spend(u)
    assert p.budget() == {"limit_usd": None, "spent_usd": 8.0, "reached": False}


def test_a_limit_needs_prices():
    with pytest.raises(ValueError, match="needs a price"):
        AgentsConfig(daily_limit_usd=5, extractor={"model": "some-model"})


# ---------------------------------------------------------------- the starter setup


def test_the_starter_setup_waits_for_a_person_and_writes_excel(tmp_path, script):
    import io

    import openpyxl

    p = make_pipeline(tmp_path, "starter", script)
    script.add("invoice", {"invoice_number": "I-7", "invoice_date": "2026-12-01", "supplier_company": "Bharat Tools", "subtotal": 1000.0,
                           "tax_amount": 180.0, "total_due": 1180.0}, [{"description": "Drill", "quantity": 2, "unit_price": 500.0, "amount": 1000.0}])
    pid = p.enqueue_files([("i.pdf", text_pdf(TEXT))])
    p.process_next()
    [job] = p.jobs.packet_jobs(pid)
    assert job.status == "needs_review" and not [f for f in job.flags if f.severity != "info"]
    job = p.approve(job.id, "ana")
    assert job.status == "exported"
    rows = list(openpyxl.load_workbook(io.BytesIO(p.exporter.render(job)[0])).active.values)
    assert rows[0][0] == "Invoice number" and rows[1][0] == "I-7" and rows[1][-1] == 1180
