"""The review API end to end, over HTTP."""

from __future__ import annotations

import copy
import time

import pytest
from conftest import MIDWEST_EXTRACT, make_pipeline, summit_order, text_pdf
from fastapi.testclient import TestClient

from intakeflow.api import create_app

TEXT = "a page with enough words on it to count as a text layer"
H = {"X-Requested-With": "intakeflow"}


def make_client(p, **kw) -> TestClient:
    return TestClient(create_app(p, **kw), base_url="http://localhost", headers=H)


def upload(client, *files, **data) -> dict:
    r = client.post("/api/upload", files=[("files", f) for f in files], data=data)
    assert r.status_code == 202, r.text
    for _ in range(200):
        d = client.get(f"/api/uploads/{r.json()['upload_id']}").json()
        if d["status"] in ("done", "failed"):
            return d
        time.sleep(0.02)
    raise AssertionError(d)


@pytest.fixture
def client(tmp_path, script):
    p = make_pipeline(tmp_path, "purchase_order", script)
    with make_client(p) as c:
        c.pipeline = p
        yield c


def test_review_flow_over_http(pipeline, handler, samples):
    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    with make_client(pipeline) as client:
        d = upload(client, ("po.pdf", (samples / "po_midwest_clean.pdf").read_bytes(), "application/pdf"), sender="dana@midwestindustrial.com")
        [job] = d["documents"]
        jid = job["id"]
        listing = client.get("/api/jobs?status=needs_review").json()
        assert [j["id"] for j in listing["items"]] == [jid] and listing["total"] == 1 and listing["counts"]["needs_review"] == 1
        assert job["errors"] >= 2

        full = client.get(f"/api/jobs/{jid}").json()
        assert "price_mismatch" in {f["code"] for f in full["flags"]} and full["file_stored"]
        pages = client.get(f"/api/jobs/{jid}/pages").json()
        assert pages["pages"][0]["number"] == 1 and "header.po_number" in pages["boxes"]
        png = client.get(f"/api/jobs/{jid}/pages/1.png")
        assert png.headers["content-type"] == "image/png" and png.content[:4] == b"\x89PNG"
        assert client.get(f"/api/jobs/{jid}/pages/99.png").status_code == 404
        pdf = client.get(f"/api/jobs/{jid}/file")
        assert pdf.headers["content-type"] == "application/pdf" and "sandbox" in pdf.headers["content-security-policy"]
        assert "CUSTOMER_NO" in client.get(f"/api/jobs/{jid}/output").text

        doc = full["document"]
        doc["lines"][2]["unit_price"]["value"] = 11.5
        edit = {"header": doc["header"], "lines": doc["lines"][:3], "version": full["version"]}
        assert client.post(f"/api/jobs/{jid}/document", json=edit).status_code == 200
        stale = client.post(f"/api/jobs/{jid}/document", json=edit)
        assert stale.status_code == 409  # someone else (here: ourselves) changed it since
        assert client.post(f"/api/jobs/{jid}/approve").json()["status"] == "exported"
        events = client.get(f"/api/jobs/{jid}").json()["events"]
        assert [e["action"] for e in events][-2:] == ["edited", "exported"]


def test_open_errors_must_be_accepted_on_purpose(client, script):
    summit_order(script, unit_price=99.0)
    [job] = upload(client, ("po.pdf", text_pdf(TEXT), "application/pdf"), sender="jake@summithw.com")["documents"]
    assert job["status"] == "needs_review"
    r = client.post(f"/api/jobs/{job['id']}/approve")
    assert r.status_code == 409
    assert client.post(f"/api/jobs/{job['id']}/approve", json={"accept_errors": True}).json()["status"] == "exported"


def test_match_picker_and_learning(client, script):
    unknown = {"vendor_item_number": "OLD-77", "description": "zinc hex bolt"}
    summit_order(script, "S-1", **unknown)
    [job] = upload(client, ("a.pdf", text_pdf(TEXT), "application/pdf"), sender="jake@summithw.com")["documents"]
    found = client.get(f"/api/jobs/{job['id']}/match", params={"where": "lines[0].item", "q": "HX-1420"}).json()["rows"]
    row = next(r["id"] for r in found if r["record"]["item_number"] == "HX-1420-ZP")
    r = client.post(f"/api/jobs/{job['id']}/match", json={"where": "lines[0].item", "record": row, "remember": True})
    assert r.status_code == 200, r.text
    [taught] = client.get("/api/learned").json()
    assert client.delete(f"/api/learned/{taught['id']}").status_code == 200
    assert client.delete(f"/api/learned/{taught['id']}").status_code == 404
    assert client.get("/api/learned").json() == []


def test_reject_and_missing_documents(client, script):
    summit_order(script, unit_price=99.0)
    [job] = upload(client, ("po.pdf", text_pdf(TEXT), "application/pdf"))["documents"]
    assert client.post(f"/api/jobs/{job['id']}/reject", json={"reason": "wrong customer"}).json()["status"] == "rejected"
    assert client.post(f"/api/jobs/{job['id']}/approve").status_code == 409
    for call in ("", "/file", "/pages", "/output"):
        assert client.get(f"/api/jobs/nope{call}").status_code == 404
    assert client.get("/api/uploads/nope").status_code == 404
    assert client.get("/api/nope").status_code == 404


def test_only_document_files_are_accepted(client):
    for name, data in {"x.exe": b"MZ", "page.html": b"<script>", "empty.pdf": b"", "fake.pdf.html": b"<b>"}.items():
        assert client.post("/api/upload", files=[("files", (name, data))]).status_code == 415, name
    assert client.post("/api/upload", files=[("files", (f"{i}.pdf", b"%PDF")) for i in range(21)]).status_code == 413


def test_text_from_a_document_never_becomes_markup(client, script):
    """Regression: the first version rendered document text into HTML."""
    evil = "<script>alert(1)</script>"
    summit_order(script, evil, description=evil)
    [job] = upload(client, (f"{evil}.pdf", text_pdf(TEXT), "application/pdf"), subject=evil)["documents"]
    got = client.get(f"/api/jobs/{job['id']}")
    assert got.headers["content-type"] == "application/json" and got.headers["x-content-type-options"] == "nosniff"
    page = client.get(f"/documents/{job['id']}")
    assert evil not in page.text and "<script>" not in page.text
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe" not in csp and "frame-ancestors 'none'" in csp


def test_reference_upload_checks_columns_and_keeps_the_old_file(client, tmp_path):
    f = tmp_path / "purchase_order" / "reference" / "items.csv"
    old = f.read_text()
    assert client.get("/api/reference/items.csv").text == old
    bad = client.put("/api/reference/items", files={"file": ("i.csv", "a,b\n1,2\n")})
    assert bad.status_code == 400 and "item_number" in bad.json()["detail"] and f.read_text() == old
    assert client.put("/api/reference/items", files={"file": ("i.csv", "")}).status_code == 400
    head, first, *_ = old.splitlines()
    r = client.put("/api/reference/items", files={"file": ("i.csv", f"{head}\n{first}\n")})
    assert r.json()["rows"] == 1 and (f.parent / "items.csv.previous").read_text() == old
    assert client.put("/api/reference/nope", files={"file": ("i.csv", "a\n1")}).status_code == 404


def test_settings_never_show_secrets(tmp_path, script, monkeypatch):
    for k in ("ACCOUNT_ID", "CLIENT_ID", "CERTIFICATE_ID"):
        monkeypatch.setenv(f"NETSUITE_{k}", "sekrit-" + k)
    monkeypatch.setenv("NETSUITE_PRIVATE_KEY_PATH", str(tmp_path / "missing.pem"))
    p = make_pipeline(tmp_path, "purchase_order", script, lambda c: c.update(apply_presets=["netsuite_sales_order"]))
    with make_client(p) as c:
        r = c.get("/api/settings")
        assert r.status_code == 200 and "sekrit" not in r.text
        assert r.json()["connections"] == [{"name": "netsuite", "type": "netsuite"}] and r.json()["reference_error"]
        t = c.post("/api/connections/netsuite/test").json()
        assert t["ok"] is False and t["message"]


def test_dashboard(client, script):
    summit_order(script, "S-1")
    summit_order(script, "S-2", unit_price=99.0)
    for i in range(2):
        upload(client, (f"{i}.pdf", text_pdf(f"{TEXT} {i}"), "application/pdf"), sender="jake@summithw.com")
    d = client.get("/api/stats?days=7").json()
    assert (d["documents"], d["exported"], d["straight_through"], d["waiting"]) == (2, 1, 1, 1)
    assert d["by_day"][-1]["straight_through"] == 1 and len(d["by_day"]) == 7
    assert "price_mismatch" in {h["code"] for h in d["held_for"]}


def test_health_and_screen(client):
    assert client.get("/health").json()["ok"] is True
    assert client.get("/ui/app.js").status_code == 200 and client.get("/ui/../auth.py").status_code != 500
    assert client.get("/ui/index.html").status_code == 404
