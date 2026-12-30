from __future__ import annotations

import copy
import json
import stat

import pytest
import yaml
from conftest import MIDWEST_EXTRACT

from intakeflow.config import AgentModel, AgentsConfig
from intakeflow.llm import ClaudeCodeLLM, LLMError, pdf_block, strict_object, text_block

FAKE_CLI = """#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
msg = json.loads(sys.stdin.readline())
open({log!r}, "w").write(json.dumps({{"args": args, "msg": msg}}))
print(json.dumps({{"type": "system", "subtype": "init"}}))
if {fail}:
    print(json.dumps({{"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "boom"}}))
else:
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                       "structured_output": {{"answer": "ok"}},
                       "usage": {{"input_tokens": 3, "cache_creation_input_tokens": 100, "output_tokens": 9}}}}))
"""


def _fake(tmp_path, fail=False):
    log = tmp_path / "call.json"
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLI.format(log=str(log), fail=fail))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe), log


def test_claude_code_backend_sends_same_request(tmp_path, monkeypatch):
    exe, log = _fake(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    llm = ClaudeCodeLLM(AgentsConfig(provider="claude_code"), binary=exe)
    schema = strict_object({"answer": {"type": "string"}})
    out = llm.structured(task="extract", agent=AgentModel(effort="high"), system="SYS",
                         content=[text_block("hi"), pdf_block(b"%PDF")], schema=schema)
    assert out == {"answer": "ok"}
    call = json.loads(log.read_text())
    a = call["args"]
    assert a[a.index("--system-prompt") + 1] == "SYS"
    assert json.loads(a[a.index("--json-schema") + 1]) == schema
    assert a[a.index("--effort") + 1] == "high" and a[a.index("--tools") + 1] == ""
    assert [b["type"] for b in call["msg"]["message"]["content"]] == ["text", "document"]
    assert llm.usage.input_tokens == 103 and llm.usage.output_tokens == 9


def test_claude_code_backend_error(tmp_path):
    exe, _ = _fake(tmp_path, fail=True)
    llm = ClaudeCodeLLM(AgentsConfig(provider="claude_code"), binary=exe)
    with pytest.raises(LLMError, match="boom"):
        llm.structured(task="t", agent=AgentModel(), system="s", content=[text_block("x")],
                       schema=strict_object({"a": {"type": "string"}}))


def test_eval_scores_cases(pipeline, handler, samples, tmp_path, monkeypatch, capsys):
    from intakeflow import evaluate

    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    cases = tmp_path / "cases.yaml"
    cases.write_text(yaml.safe_dump({"cases": [{
        "id": "midwest", "file": str(samples / "po_midwest_clean.pdf"), "sender": "dana@midwestindustrial.com",
        "expect": {"status": "needs_review",
                   "fields": {"header.po_number": "4500-7781", "resolved.customer_id": "C10045"},
                   "lines": [{"resolved.item_number": "HX-1420-ZP", "quantity": 500}, {}, {}, {"resolved.item_number": None}],
                   "flags_include": ["price_mismatch"], "flags_exclude": ["duplicate_po"]}}]}))
    r = evaluate.evaluate_case(pipeline, yaml.safe_load(cases.read_text())["cases"][0], tmp_path)
    assert r.error is None
    assert r.passed == len(r.checks), [c for c in r.checks if not c.ok]
    assert evaluate.same(0.38, "0.380") and evaluate.same("ab  c", "AB C") and not evaluate.same("x", None)


def test_eval_pairs_lines_by_key():
    from intakeflow.evaluate import evaluate_document
    from intakeflow.models import Job

    read = [{"item_no": "0001", "quantity": 5}, {"item_no": "0003", "quantity": 7}, {"item_no": "0003", "quantity": 8}]
    job = Job(tenant="t", source="folder", message_id="m", document_type="order", status="exported",
              document={"document_type": "order", "header": {}, "lines": [{k: {"value": v} for k, v in r.items()} for r in read]})
    want = [{"item_no": "0001", "quantity": 5}, {"item_no": "0002", "quantity": 6}, {"item_no": "0003", "quantity": 7}, {"item_no": "0003", "quantity": 8}]

    def wrong(expect):
        return [c.name for c in evaluate_document(job, expect).checks if not c.ok]

    assert wrong({"line_key": "item_no", "lines": want}) == ["line_count", "lines[1].item_no", "lines[1].quantity"]
    assert len(wrong({"lines": want})) > 3  # by position every line after the missed one is off


def test_standalone_extract_needs_no_erp(handler, samples):
    from intakeflow.llm import FakeLLM
    from intakeflow.standalone import extract_file, load_fields, write_extraction_csv

    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    types, agents = load_fields(None)  # built-in PO fields, no tenant/ERP data
    r = extract_file(samples / "po_midwest_clean.pdf", types, agents, llm=FakeLLM(handler))
    assert r["document_type"] == "purchase_order"
    assert r["header"]["po_number"]["value"] == "4500-7781" and len(r["lines"]) == 4
    assert [t for t, _ in handler.seen] == ["extract"]  # single type: no classify, no matching
    out = samples / "x.csv"
    write_extraction_csv([r], out)
    import csv as _csv

    rows = list(_csv.DictReader(open(out)))
    assert len(rows) == 4 and rows[0]["line.vendor_item_number"] == "HX-1420-ZP"


def test_inbox_check_is_read_only(tmp_path, samples):
    from email.message import EmailMessage

    from intakeflow.standalone import inbox_check, load_sources

    drop = tmp_path / "drop"
    drop.mkdir()
    m = EmailMessage()
    m["From"], m["Subject"] = "buyer@glfab.com", "PO"
    m.set_content("see attached")
    m.add_attachment((samples / "po_midwest_clean.pdf").read_bytes(), maintype="application", subtype="pdf", filename="po.pdf")
    m.add_attachment(b"\x89PNG tiny", maintype="image", subtype="png", filename="logo.png")
    (drop / "a.eml").write_bytes(m.as_bytes())
    (tmp_path / "inbox.yaml").write_text("sources:\n  - {type: folder, path: ./drop}\n")
    srcs, base = load_sources(tmp_path / "inbox.yaml")
    rep = inbox_check(srcs, base, download=tmp_path / "pulled")
    atts = rep[0]["messages"][0]["attachments"]
    assert [(a["filename"], a["supported"]) for a in atts] == [("po.pdf", True), ("logo.png", False)]
    assert (drop / "a.eml").exists()  # not moved / marked
    assert (tmp_path / "pulled" / "a.eml" / "po.pdf").exists()


def test_low_confidence_severity_follows_config(pipeline, handler, samples):
    ext = copy.deepcopy(MIDWEST_EXTRACT)
    ext["header"]["buyer_phone"] = {"value": "555-0144", "confidence": 0.5, "page": 1, "evidence": "555-0144"}
    ext["header"]["po_number"]["confidence"] = 0.5
    ext["ambiguities"] = [{"field": "header.buyer_phone", "issue": "main line", "impact": "minor"}]
    handler.extracts.append(ext)
    [job] = pipeline.process_file(samples / "po_midwest_clean.pdf", sender="dana@midwestindustrial.com")
    sev = {(f.code, f.field): f.severity for f in job.flags}
    assert sev[("low_confidence", "header.buyer_phone")] == "info"
    assert sev[("low_confidence", "header.po_number")] == "warning"
    assert sev[("extractor_note", "header.buyer_phone")] == "info"


def test_removed_pages_are_explained_and_page_numbers_mapped_back(pipeline, handler, samples):
    from conftest import GREATLAKES_EXTRACT

    handler.extracts.append(copy.deepcopy(GREATLAKES_EXTRACT))  # model cites page 1 of the cleaned PDF
    [job] = pipeline.process_file(samples / "po_greatlakes_fax.pdf", sender="purchasing@glfab.com")
    prompt = next(c for t, c in handler.seen if t == "extract")[0]["text"]
    assert "Removed before extraction: page 1 (cover sheet)" in prompt
    assert job.document.header["po_number"].page == 2  # page 2 of the original fax


def test_exact_erp_match_downgrades_low_confidence(pipeline, handler, samples):
    ext = copy.deepcopy(MIDWEST_EXTRACT)
    ext["line_items"][0]["vendor_item_number"]["confidence"] = 0.6  # HX-1420-ZP: exact item master hit
    ext["line_items"][3]["vendor_item_number"]["confidence"] = 0.6  # ZZ-999: no ERP match
    handler.extracts.append(ext)
    [job] = pipeline.process_file(samples / "po_midwest_clean.pdf", sender="dana@midwestindustrial.com")
    sev = {f.field: f.severity for f in job.flags if f.code == "low_confidence"}
    assert sev["lines[0].vendor_item_number"] == "info"
    assert sev["lines[3].vendor_item_number"] == "warning"


@pytest.fixture
def api(monkeypatch):
    """A stand-in for the Claude API on this machine: keeps each request and streams the next prepared answer."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Server(HTTPServer):
        answers: list = []
        seen: list = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            self.server.seen.append(({k.lower(): v for k, v in self.headers.items()}, body))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            usage = {"input_tokens": 10, "output_tokens": 1}
            for kind, data in [
                ("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                                               "stop_reason": None, "stop_sequence": None, "usage": usage}}),
                ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": json.dumps(self.server.answers.pop(0))}}),
                ("content_block_stop", {"index": 0}),
                ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 5}}),
                ("message_stop", {}),
            ]:
                self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())

    s = Server(("127.0.0.1", 0), Handler)
    s.answers, s.seen = [], []
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield s
    s.shutdown()
    s.server_close()


def test_extract_command_reads_a_file_with_an_api_key(api, samples, tmp_path):
    from typer.testing import CliRunner

    from intakeflow.cli import app

    api.answers.append(MIDWEST_EXTRACT)
    out = tmp_path / "out.json"
    r = CliRunner().invoke(app, ["extract", str(samples / "po_midwest_clean.pdf"), "-o", str(out)])
    assert r.exit_code == 0, r.output
    assert json.loads(out.read_text())["header"]["po_number"]["value"] == "4500-7781"
    headers, body = api.seen[0]
    assert "test-key" in (headers.get("x-api-key") or headers.get("authorization", "")) and body["model"].startswith("claude-")
    assert body["output_config"]["format"]["type"] == "json_schema" and body["output_config"]["effort"] == "high"
    assert "document" in [b["type"] for b in body["messages"][0]["content"]]
    assert "HEADER FIELDS" in body["system"][0]["text"]


def test_discover_command_writes_a_first_configuration(api, samples, tmp_path):
    from typer.testing import CliRunner

    from intakeflow.cli import app

    api.answers.append({
        "document_type": {"name": "purchase_order", "description": "An order", "classification_hints": []},
        "header_fields": [{"name": "po_number", "type": "string", "description": "", "required": True, "aliases": ["PO #"]}],
        "line_item_fields": [], "layout": "header_only", "notes": "",
        "output_columns": [{"name": "CUSTOMER_PO", "source": "header.po_number", "value": None, "format": None}],
        "matchers_needed": [{"name": "customer", "description": "by name", "level": "header"}]})
    folder = tmp_path / "s"
    folder.mkdir()
    (folder / "a.pdf").write_bytes((samples / "po_midwest_clean.pdf").read_bytes())
    out = tmp_path / "config.yaml"
    r = CliRunner().invoke(app, ["discover", "-s", str(folder), "-o", str(out)])
    assert r.exit_code == 0, r.output
    proposal = yaml.safe_load(out.read_text())
    assert proposal["document_types"][0]["header_fields"][0]["aliases"] == ["PO #"]
    assert proposal["outputs"]["purchase_order"]["columns"] == [{"name": "CUSTOMER_PO", "source": "header.po_number"}]
    assert proposal["_todo"]["matchers_needed"][0]["name"] == "customer"  # what a person still has to write
