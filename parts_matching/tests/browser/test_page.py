"""The /parts page in a real browser: choose an item, write an instruction, look at it on a phone."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")
import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, str(Path(__file__).parents[1]))
from test_pipeline import Desk  # noqa: E402

from partsmatch.web import build_app  # noqa: E402

LINES = [
    {"description": "Hex bolts 3/8-16 x 1 grade 8 yellow zinc", "quantity": 2, "uom": "box"},
    {"description": "HX HD CS 3/8-16 X 1 G8 GOLDCHROME", "quantity": 10},
    {"description": "3/8-16 x 1 hex cap screw", "quantity": 100},
]


@pytest.fixture
def site(tmp_path):
    d = Desk(tmp_path / "t")
    d.instruction = {"effects": [{"do": "means", "phrase": "GOLDCHROME", "facts": [{"fact": "finish", "value": "yellow zinc"}], "fact": None, "value": None, "when": [], "question": None}],
                     "understood": "GOLDCHROME is read as yellow zinc.", "problem": None}
    d.pdf("quote_request", LINES, request_number="RFQ-9")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(build_app(d.p, start_workers=False), port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://localhost:{port}/parts"
    server.should_exit = True
    t.join(5)


@pytest.fixture
def page():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        pg = b.new_page(viewport={"width": 1280, "height": 1000})
        pg.set_default_timeout(8000)
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        yield pg
        b.close()


def share(page) -> str:
    return page.locator(".queue button.on .bar .sure").evaluate("e => e.style.width")


def test_choose_an_item_and_teach_the_system(site, page):
    page.goto(site)
    before = share(page)
    line = page.locator('[data-line="2"]')
    line.locator('button:has-text("Use this")').first.click()
    page.wait_for_selector("text=Line 3 is ")
    assert share(page) != before  # the list on the left follows
    page.click("text=All lines")
    line = page.locator('[data-line="1"]')
    if not page.locator('[data-line="1"] .teach:visible').count():
        line.locator("summary").click()
        line.locator("text=Write an instruction").click()
    line.locator(".teach textarea").fill("GOLDCHROME is what they call yellow zinc")
    page.click("text=Check this instruction")
    page.wait_for_selector("text=GOLDCHROME is read as yellow zinc.")
    page.click("text=Switch it on")
    page.wait_for_function("() => document.querySelector('[data-line=\"1\"] .chip')?.textContent === 'Matched' || !document.querySelector('[data-line=\"1\"]')")
    page.goto(site + "#instructions")
    page.wait_for_selector("text=GOLDCHROME is what they call yellow zinc")
    assert page.errors == []


@pytest.mark.parametrize("tab", ["requests", "instructions", "families", "records"])
def test_nothing_sticks_out_on_a_phone(site, page, tab):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{site}#{tab}")
    page.wait_for_function("() => document.querySelector('#main').children.length && !document.querySelector('#main > .loading')")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth") and page.errors == []
