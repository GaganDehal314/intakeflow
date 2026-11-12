from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from conftest import MIDWEST_EXTRACT
from intakeflow.api import create_app


def test_review_flow_over_http(pipeline, handler, samples, monkeypatch):
    monkeypatch.setenv("INTAKEFLOW_API_TOKEN", "t0ken")
    client = TestClient(create_app(pipeline))
    auth = {"Authorization": "Bearer t0ken"}

    assert client.get("/api/jobs").status_code == 401

    handler.extracts.append(copy.deepcopy(MIDWEST_EXTRACT))
    with open(samples / "po_midwest_clean.pdf", "rb") as f:
        r = client.post("/api/upload", files={"file": ("po.pdf", f, "application/pdf")},
                        data={"sender": "dana@midwestindustrial.com"}, headers=auth)
    assert r.status_code == 200, r.text
    job_id = r.json()[0]["id"]

    listing = client.get("/api/jobs?status=needs_review", headers=auth).json()
    assert listing[0]["id"] == job_id and listing[0]["errors"] >= 2

    page = client.get(f"/jobs/{job_id}", headers=auth)
    assert page.status_code == 200 and "price_mismatch" in page.text
    assert client.get(f"/api/jobs/{job_id}/file", headers=auth).headers["content-type"] == "application/pdf"
    assert "CUSTOMER_NO" in client.get(f"/api/jobs/{job_id}/preview.csv", headers=auth).text

    job = client.get(f"/api/jobs/{job_id}", headers=auth).json()
    doc = job["document"]
    doc["lines"][2]["unit_price"]["value"] = 11.5
    r = client.post(f"/api/jobs/{job_id}/document", json={"header": doc["header"], "lines": doc["lines"][:3]}, headers=auth)
    assert r.status_code == 200
    r = client.post(f"/api/jobs/{job_id}/approve", headers=auth)
    assert r.json()["status"] == "exported"
    events = client.get(f"/api/jobs/{job_id}", headers=auth).json()["events"]
    assert [e["action"] for e in events][-2:] == ["edited", "exported"]
