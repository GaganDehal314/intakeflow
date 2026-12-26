"""The parts page's addresses: what a reviewer does, and who may do it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_pipeline import Desk

from partsmatch.web import build_app

H = {"X-Requested-With": "intakeflow"}
LINE = {"description": "HX HD CS 3/8-16 X 1 G8 GOLDCHROME", "quantity": 10}


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path / "t")


@pytest.fixture
def web(desk):
    return TestClient(build_app(desk.p, start_workers=False), base_url="http://localhost", headers=H)


def test_a_reviewer_corrects_a_line_and_teaches_it(desk, web):
    j = desk.pdf("quote_request", [LINE])
    d = web.get(f"/api/parts/documents/{j.id}").json()
    x = d["open_lines"][0]
    assert x["match"] in ("confirm", "ask") and "GOLDCHROME" in x["understood"]["unread"] and x["options"]
    d = web.post(f"/api/parts/documents/{j.id}/lines/0/choose", json={"item_number": "F-1001", "version": d["version"]}).json()
    assert (d["open_lines"][0]["match"], d["open_lines"][0]["item"]["item_number"]) == ("sure", "F-1001")
    s = web.get(f"/api/parts/documents/{j.id}/lines/0/suggest", params={"item": "F-1001"}).json()["suggestion"]
    assert s["effects"] == [{"do": "means", "phrase": "GOLDCHROME", "facts": {"finish": "yellow zinc"}}]
    i = web.post("/api/parts/instructions", json={"job_id": j.id, "line": 0, "text": s["text"], "item": "F-1001", "effects": s["effects"]}).json()
    assert i["report"]["ok"] and i["effects_text"] == ['"GOLDCHROME" is read as finish yellow zinc']
    assert web.get("/api/parts/instructions").json()["items"] == []  # a draft is not in force
    assert web.post(f"/api/parts/instructions/{i['id']}/switch", json={"on": True}).json()["status"] == "active"
    assert desk.pdf("quote_request", [LINE | {"quantity": 11}]).status == "exported"
    fam = next(f for f in web.get("/api/parts/families").json()["items"] if f["name"] == "screw")
    assert fam["notes"] == [s["text"]] and "grade" in fam["instructions"]


def test_search_health_and_pages(web):
    assert [i["item_number"] for i in web.get("/api/parts/items", params={"q": "6205-2RSH"}).json()["items"]][0] == "B-4001"
    assert web.get("/api/parts/items", params={"q": "x"}).json()["items"] == []
    h = web.get("/api/parts/health").json()
    assert h["items"] == 7 and h["doubles"] == []
    assert web.get("/api/parts/documents").json() == {"items": []}
    for path, kind in (("/parts", "text/html"), ("/parts/parts.js", "javascript"), ("/parts/parts.css", "text/css"), ("/", "text/html")):
        r = web.get(path)
        assert r.status_code == 200 and kind in r.headers["content-type"], path
    assert "default-src 'none'" in web.get("/parts").headers["content-security-policy"]


def test_mistakes_are_answered_in_words(desk, web):
    j = desk.pdf("quote_request", [LINE])
    post = lambda **kw: web.post("/api/parts/instructions", json={"job_id": j.id, "line": 0, "text": "a sentence", "item": "F-1001", **kw})  # noqa: E731
    assert post(line=9).status_code == 409 and post(text="x").status_code == 409
    assert "one of" in post(effects=[{"do": "delete"}]).json()["detail"]
    assert "no characteristic" in post(effects=[{"do": "assume", "fact": "colour", "value": "red"}]).json()["detail"]
    assert web.get("/api/parts/documents/nope").status_code == 404 and web.post("/api/parts/instructions/nope/switch", json={"on": True}).status_code == 404
    assert web.post(f"/api/parts/documents/{j.id}/lines/0/choose", json={"item_number": "NOPE"}).status_code == 409


def test_only_reviewers_decide_and_only_from_the_page(desk):
    app = build_app(desk.p, start_workers=False, local_only=False)
    out = TestClient(app, base_url="http://intake.example", headers=H)
    assert out.get("/api/parts/documents").status_code == 401 and out.get("/api/parts/health").status_code == 401
    _, secret = app.state.auth.create_key("screen", "viewer", "t")
    see = TestClient(app, base_url="http://intake.example", headers={"Authorization": f"Bearer {secret}"})
    assert see.get("/api/parts/documents").status_code == 200
    assert see.post("/api/parts/instructions", json={"job_id": "x", "line": 0, "text": "a sentence"}).status_code == 403
    other = TestClient(build_app(desk.p, start_workers=False), base_url="http://localhost")
    assert other.post("/api/parts/instructions", json={"job_id": "x", "line": 0, "text": "a sentence"}).status_code == 403
