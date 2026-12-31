"""Tabs: several clients in one install, each with everything of its own."""

from datetime import timedelta

import pytest
import yaml
from conftest import make_pipeline, summit_order, text_pdf
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from intakeflow import tabs as tb
from intakeflow.api import create_app
from intakeflow.auth import hash_password, hash_token
from intakeflow.cli import app as cli
from intakeflow.models import utcnow

H = {"X-Requested-With": "intakeflow"}


@pytest.fixture
def p(tmp_path, script):
    return make_pipeline(tmp_path, "purchase_order", script)


def client(p, **kw):
    return TestClient(create_app(p, start_workers=False, **kw), base_url="http://localhost", headers=H, follow_redirects=False)


def add(c, name="North Freight", template="bill_of_lading"):
    r = c.post("/api/tabs", json={"name": name, "template": template})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_a_tab_has_everything_of_its_own(p, script):
    c = client(p)
    summit_order(script, "S-1")
    c.post("/api/upload", files={"files": ("S-1.pdf", text_pdf("PURCHASE ORDER|S-1"))})
    p.process_next()
    c.put("/api/instructions/field-rules.md", json={"text": "# Rules of the main workspace"})
    tab = add(c)
    assert tab == "north-freight"
    s = c.get(f"/tab/{tab}/api/session").json()
    assert s["tenant"] == "North Freight" and s["document_types"] == ["bill_of_lading"] and s["inboxes"] == 0
    assert [t["name"] for t in s["tabs"]] == [p.cfg.tenant, "North Freight"] and s["tabs"][0]["todo"] == c.get("/api/jobs?status=needs_review").json()["total"]
    assert c.get("/api/jobs").json()["total"] == 1 and c.get(f"/tab/{tab}/api/jobs").json()["total"] == 0
    assert c.get(f"/tab/{tab}/api/instructions").json()["files"] == []
    doc = c.get("/api/jobs").json()["items"][0]["id"]
    assert c.get(f"/tab/{tab}/api/jobs/{doc}").status_code == 404
    assert c.put(f"/tab/{tab}/api/instructions/field-rules.md", json={"text": "# Rules of the tab"}).status_code == 200
    assert "main" in c.get("/api/instructions").json()["files"][0]["text"]
    assert c.post(f"/tab/{tab}/api/upload", files={"files": ("bill.pdf", text_pdf("BILL OF LADING"))}).status_code == 202
    assert len(c.get(f"/tab/{tab}/api/jobs").json()["processing"]) == 1 and not c.get("/api/jobs").json()["processing"]
    for page in ("/", "/layouts", "/dashboard", ""):
        assert c.get(f"/tab/{tab}{page}").status_code in (200, 307)
    assert c.get(f"/tab/{tab}/api/layouts").status_code == 200


def test_the_install_decides_for_every_tab(p):
    p.cfg.agents.daily_limit_usd, p.cfg.timezone, p.cfg.storage.keep_documents_days, p.cfg.review.approve_every_document = 2.0, "Asia/Kolkata", 7, True
    a = create_app(p, start_workers=False)
    c = TestClient(a, base_url="http://localhost", headers=H)
    tab = add(c)
    p.jobs.add_spend(p._day(), 2.5)
    b = c.get(f"/tab/{tab}/api/jobs").json()["budget"]
    assert b == {"limit_usd": 2.0, "spent_usd": 2.5, "reached": True}  # one limit for all, not one each
    s = c.get(f"/tab/{tab}/api/settings").json()
    assert s["timezone"] == "Asia/Kolkata" and s["retention"]["originals_days"] == 7 and s["review"]["approve_every_document"] is True


def test_tabs_are_still_there_after_a_restart_and_waiting_documents_are_read(p, script):
    c = client(p)
    tab = add(c, "Second", "purchase_order")
    c.post(f"/tab/{tab}/api/upload", files={"files": ("S-2.pdf", text_pdf("PURCHASE ORDER|S-2"))})
    summit_order(script, "S-2")
    import time
    with TestClient(create_app(p), base_url="http://localhost", headers=H) as again:
        for _ in range(100):
            d = again.get(f"/tab/{tab}/api/jobs").json()
            if d["total"] and d["items"][0]["status"] not in ("received", "processing"):
                break
            time.sleep(0.1)
        assert d["items"][0]["number"] == "S-2"
        assert again.get("/api/jobs").json()["total"] == 0


@pytest.mark.parametrize("name", ["", "   ", "x" * 61, "${ANTHROPIC_API_KEY}", "<b>", "--", "a\x00b"])
def test_names_that_are_refused(p, name):
    c = client(p)
    assert c.post("/api/tabs", json={"name": name, "template": "starter"}).status_code == 400
    assert c.get("/api/tabs").json()["tabs"] == [{"id": "", "name": p.cfg.tenant, "todo": 0}]


def test_odd_names_and_doubles(p):
    c = client(p)
    odd = 'Müller "A: B" & Söhne #1'
    first = add(c, odd)
    assert c.get(f"/tab/{first}/api/session").json()["tenant"] == odd
    assert c.post("/api/tabs", json={"name": odd.upper(), "template": "starter"}).status_code == 400
    assert add(c, "日本") == "tab"
    assert add(c, "A&B") == "a-b" and add(c, "A B") == "a-b-2"
    assert c.post("/api/tabs", json={"name": "Other", "template": "../../etc"}).status_code == 400
    assert [t["id"] for t in c.get("/api/tabs").json()["tabs"]] == ["", first, "tab", "a-b", "a-b-2"]  # in the order they were made


def test_rename(p):
    c = client(p)
    tab = add(c)
    other = add(c, "Other")
    assert c.patch(f"/tab/{tab}/api/tabs/{tab}", json={"name": "North Freight Lines"}).status_code == 200
    assert c.get(f"/tab/{tab}/api/session").json()["tenant"] == "North Freight Lines"
    assert "North Freight Lines" in [t["name"] for t in client(p).get("/api/tabs").json()["tabs"]]  # on disk as well
    assert c.patch(f"/api/tabs/{other}", json={"name": "north freight lines"}).status_code == 400
    assert c.patch("/api/tabs/nobody", json={"name": "X"}).status_code == 404


def test_a_mistake_in_one_tab_does_not_stop_the_others(p):
    c = client(p)
    tab, good = add(c), add(c, "Good")
    f = p.cfg.resolve_path("tabs") / tab / "config.yaml"
    right = f.read_text()
    f.write_text("tenant: Broken\ndocument_types: 3\n")
    with TestClient(create_app(p, start_workers=True), base_url="http://localhost", headers=H, follow_redirects=False) as again:
        r = again.get(f"/tab/{tab}/api/session")
        assert r.status_code == 404 and "config.yaml has a mistake" in r.json()["detail"]
        assert again.get(f"/tab/{good}/api/session").status_code == 200 and again.get("/api/session").status_code == 200
        f.write_text(right + "\n# repaired\n")
        import os
        os.utime(f, (1, 1))
        assert again.get(f"/tab/{tab}/api/session").json()["tenant"] == "North Freight"


def test_who_may_do_what_and_what_strangers_learn(p):
    p.jobs.add_user("admin@example.com", "A", "admin", hash_password("a long password"))
    r = p.jobs.add_user("rev@example.com", "R", "reviewer", hash_password("a long password"))
    p.jobs.add_session(hash_token("rtok"), r["id"], utcnow() + timedelta(hours=1))
    app = create_app(p, start_workers=False, local_only=False)
    admin, rev, stranger = (TestClient(app, base_url="http://localhost", headers=H, follow_redirects=False) for _ in range(3))
    assert admin.post("/api/login", json={"email": "admin@example.com", "password": "a long password"}).status_code == 200
    rev.cookies.set("intakeflow_session", "rtok")
    tab = add(admin)
    assert rev.post("/api/tabs", json={"name": "X", "template": "starter"}).status_code == 403
    assert rev.patch(f"/api/tabs/{tab}", json={"name": "X"}).status_code == 403
    assert rev.get(f"/tab/{tab}/api/jobs").status_code == 200  # one sign-in for all tabs
    assert len(admin.get(f"/tab/{tab}/api/users").json()) == 2 and rev.get(f"/tab/{tab}/api/users").status_code == 403
    assert admin.post(f"/tab/{tab}/api/tabs", json={"name": "Y", "template": "starter"}, headers={"X-Requested-With": ""}).status_code == 403
    # Somebody who is not signed in cannot find out which tabs there are.
    for path in ("/", "/layouts", "/api/session", "/api/jobs", "/api/tabs", "/health", "/tab", f"/tab/{tab}/", "/tab/x/api/jobs", "/ui/app.js"):
        a, b = stranger.get(f"/tab/{tab}{path}"), stranger.get(f"/tab/no-such-client{path}")
        assert (a.status_code, a.content) == (b.status_code, b.content), path
        assert b"North" not in a.content
    assert stranger.get(f"/tab/{tab}/api/jobs").status_code == 401
    assert admin.get("/tab/no-such-client/api/jobs").status_code == 404
    assert admin.get("/tab/no-such-client/").headers["location"] == "/"
    assert admin.get("/tab/..%2F..%2Fetc/api/jobs").headers["location"] == "/"


def test_signing_in_and_out_inside_a_tab(p):
    p.jobs.add_user("admin@example.com", "A", "admin", hash_password("a long password"))
    app = create_app(p, start_workers=False, local_only=False)
    c = TestClient(app, base_url="http://localhost", headers=H)
    c.post("/api/login", json={"email": "admin@example.com", "password": "a long password"})
    tab = add(c)
    c.post(f"/tab/{tab}/api/logout")
    assert c.get("/api/session").json()["signed_in"] is False
    c.post(f"/tab/{tab}/api/login", json={"email": "admin@example.com", "password": "a long password"})
    assert c.get("/api/session").json()["signed_in"] and c.get(f"/tab/{tab}/api/session").json()["user"] == "admin@example.com"


@pytest.mark.parametrize("template", tb.KINDS)
def test_every_template_makes_a_tab(p, template):
    c = client(p)
    tab = add(c, "Client", template)
    raw = yaml.safe_load((p.cfg.resolve_path("tabs") / tab / "config.yaml").read_text())
    assert raw["tenant"] == "Client" and "sources" not in raw
    assert c.get(f"/tab/{tab}/api/settings").status_code == 200


def test_the_templates_on_offer_exist():
    assert set(tb.KINDS) == {x.name for x in tb.TEMPLATES.iterdir() if (x / "config.yaml").exists()}


def test_the_command_adds_a_tab_that_a_running_server_shows(p):
    c = client(p)
    cfg = p.cfg.resolve_path("config.yaml")
    r = CliRunner().invoke(cli, ["tab", "North Freight", "-c", str(cfg), "--template", "bill_of_lading"])
    assert r.exit_code == 0 and "/tab/north-freight/" in r.output
    assert c.get("/tab/north-freight/api/session").json()["tenant"] == "North Freight"
    assert CliRunner().invoke(cli, ["tab", "north freight", "-c", str(cfg)]).exit_code == 1
    assert not list((p.cfg.resolve_path("tabs")).glob(".new-*"))
