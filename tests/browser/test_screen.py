"""The review screen in a real browser: `pytest tests/browser` (needs `playwright install chromium`)."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn
from conftest import make_pipeline, summit_order, text_pdf

from intakeflow.api import create_app

sync_api = pytest.importorskip("playwright.sync_api")

PAGE = "PURCHASE ORDER|{n}|12/14/2026\nitem|description|qty|price\n{item}|{text}|12|{price}\nplease ship prepaid by 01/15/2027"
EVIL = "<img src=x onerror=alert(1)>"


class Server:
    def __init__(self, app):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://localhost:{port}"
        self.server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        while not self.server.started:
            time.sleep(0.02)
        return self

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(10)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    pg = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
    pg.set_default_timeout(8000)
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.on("dialog", lambda d: (problems.append(f"dialog: {d.message}"), d.dismiss()))
    pg.on("console", lambda m: problems.append(m.text) if m.type == "error" and "status of 4" not in m.text else None)
    yield pg
    pg.context.close()
    assert not problems


@pytest.fixture
def p(tmp_path, script):
    p = make_pipeline(tmp_path, "purchase_order", script)
    for n, line in {"S-1": {}, "S-2": {"unit_price": 99.0}, "S-3": {"vendor_item_number": "OLD-77", "description": EVIL}}.items():
        summit_order(script, n, **line)
        text = PAGE.format(n=n, item=line.get("vendor_item_number", "HX-1420-ZP"), text="Hex bolt", price=line.get("unit_price", 38.0))
        p.enqueue_files([(f"{n}.pdf", text_pdf(text))], sender="jake@summithw.com")
        p.process_next()
    return p


def test_fix_a_price_and_teach_a_match(page, p):
    with Server(create_app(p, start_workers=False)) as s:
        page.goto(s.url)
        page.get_by_role("link", name="S-2").click()
        page.locator(".page img").wait_for()
        assert page.locator('.box[data-path="lines[0].unit_price"]').count() == 1
        page.get_by_text("PO price 99").first.click()  # the problem leads to its field
        assert page.evaluate("document.activeElement.dataset.path") == "lines[0].unit_price"
        page.keyboard.press("Control+A")
        page.keyboard.type("38")
        page.get_by_role("button", name="Save and check").click()  # saves the field still being edited
        page.get_by_text("Everything checks out now").wait_for()
        page.get_by_role("button", name="Approve and send").click()

        page.wait_for_url("**/jobs/*")  # straight on to the next one
        page.get_by_text('no item in your records matches "OLD-77"').first.wait_for()
        page.locator('[data-match="lines[0].item"]').last.click()
        page.locator(".opt", has_text="HX-1420-ZP").click()
        page.get_by_role("button", name="Use this record").click()
        page.get_by_text("Everything checks out now").wait_for()
        page.get_by_role("button", name="Approve and send").click()
        page.get_by_text("Nothing to do").wait_for()
        assert p.jobs.counts() == {"exported": 3}

        page.get_by_role("link", name="Learned matches").click()
        page.get_by_text("OLD-77").wait_for()
        page.get_by_role("link", name="Dashboard").click()
        page.get_by_text("Sent without a person").first.wait_for()
        page.get_by_role("link", name="Settings").click()
        page.get_by_text("Reference data").wait_for()


def test_first_administrator_and_a_viewer(page, p):
    app = create_app(p, local_only=False, start_workers=False)
    with Server(app) as s:
        page.goto(s.url)
        page.fill("[name=code]", app.state.auth.setup_code)
        page.fill("[name=email]", "ana@acme.com")
        page.fill("[name=password]", "correct horse battery")
        page.get_by_role("button", name="Create account").click()
        page.locator("table.docs").wait_for()
        app.state.auth.create_user("vic@acme.com", "Vic", "viewer", "correct horse battery")
        page.get_by_role("button", name="Sign out").click()
        page.fill("[name=email]", "vic@acme.com")
        page.fill("[name=password]", "correct horse battery")
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("link", name="S-2").click()
        page.locator(".page img").wait_for()
        assert page.get_by_role("button", name="Approve and send").count() == 0
        assert page.locator('[data-path="lines[0].unit_price"]:not(.box)').is_disabled()


def test_small_screens_do_not_scroll_sideways(browser, p):
    with Server(create_app(p, start_workers=False)) as s:
        pg = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
        jid = next(j.id for j in p.jobs.list() if j.status == "needs_review")
        for path in ("/", "/add", "/instructions", f"/jobs/{jid}", "/dashboard", "/learned", "/settings"):
            pg.goto(s.url + path)
            pg.locator("h1").wait_for()
            assert pg.evaluate("document.documentElement.scrollWidth") <= 390, path
        pg.context.close()


def test_from_upload_over_feedback_to_a_rule(page, tmp_path, script):
    p = make_pipeline(tmp_path, "purchase_order", script, lambda c: c.setdefault("review", {}).update(approve_every_document=True))
    order = {"name": "order.pdf", "mimeType": "application/pdf", "buffer": text_pdf(PAGE.format(n="S-1", item="HX-1420-ZP", text="Hex bolt", price=38.0))}
    summit_order(script, "S-1")
    with Server(create_app(p)) as s:
        page.goto(s.url + "/instructions")
        editor = page.locator("textarea.md")
        assert "Company context" in editor.input_value()
        editor.fill("# Company context\n\n## Who we are\nWe are the supplier.")
        page.get_by_role("button", name="Create file").click()
        page.get_by_text("Version 1, saved").wait_for()

        page.get_by_role("link", name="Add documents").click()
        page.set_input_files("input[type=file]", [order])
        page.locator("tr", has_text="order.pdf").get_by_text("Needs review").wait_for()
        assert "We are the supplier." in script.seen[-1][1]
        page.locator("td a", has_text="order.pdf").click()

        page.get_by_text("Read with company-context.md (version 1).").wait_for()
        page.locator('[data-path="header.po_number"]:not(.box)').first.focus()
        page.get_by_label("What is wrong").fill("Take the number from the stamp " + EVIL)
        assert page.get_by_label("What it is about").input_value() == "header.po_number"
        summit_order(script, "S-9")
        script.answers = [{"point": 1, "followed": True, "answer": "I now report S-9."}]
        page.get_by_role("button", name="Read again with this").click()
        page.get_by_text("I now report S-9.").wait_for()
        page.get_by_text("The new reading changed 1 value").wait_for()
        assert page.locator(".changes li").inner_text().split() == ["PO", "number", "S-1", "→", "S-9"]

        page.get_by_role("button", name="Keep as a rule").click()
        page.locator("dialog textarea").fill("Take the number from the stamp.")
        page.get_by_role("button", name="Add rule").click()
        page.get_by_text("The instructions have changed since.").wait_for()
        page.get_by_role("button", name="Approve and send").click()
        page.get_by_text("Nothing to do").wait_for()

        page.get_by_role("link", name="Instructions").click()
        page.get_by_role("link", name="field-rules.md").click()
        page.locator(".chip.ok", has_text="po_number").wait_for()
        assert "## po_number\n- Take the number from the stamp." in editor.input_value()
        page.get_by_role("button", name="unit_price").click()
        page.keyboard.type("Without tax.")
        page.keyboard.press("Control+s")
        page.get_by_text("Version 2, saved").wait_for()
        page.get_by_role("button", name="Earlier versions").click()
        page.locator("dialog .opt", has_text="Version 1").click()
        page.get_by_role("button", name="Put in the editor").click()
        assert "Without tax." not in editor.input_value()
        page.get_by_role("button", name="Save").click()
        page.get_by_text("Version 3, saved").wait_for()
        page.get_by_role("link", name="Dashboard").click()
        page.get_by_text("Right the first time").wait_for()
