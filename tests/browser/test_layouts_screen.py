"""The layouts board in a real browser: groups, a correction that becomes a rule, one that is stopped, and the paper's own mistakes."""

import json
import re

import pytest
from test_screen import Server, browser, page  # noqa: F401

from intakeflow import board
from intakeflow.api import create_app
from intakeflow.demo import run_demo

BILLS = 63


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    return run_demo(tmp_path_factory.mktemp("layouts"), "bill_of_lading")


@pytest.fixture(scope="module")
def alone(tmp_path_factory):
    """The page as `intakeflow layouts` writes it: one file, no server."""
    out = tmp_path_factory.mktemp("page") / "board.html"
    out.write_text(board.build_board("bill_of_lading"), encoding="utf-8")
    return out.as_uri()


def right(pg):
    return int(re.search(r"([\d,]+) of", pg.locator("#right small").inner_text())[1].replace(",", ""))


def open_value(pg, name, path):
    pg.locator(".list button", has_text=name).first.click()
    pg.locator(f'[data-path="{path}"] .vb').click()


def back(pg):
    pg.get_by_role("link", name="All layouts").click()
    pg.locator(".groups").wait_for()


def test_groups_and_the_pile(page, alone):  # noqa: F811
    page.goto(alone)
    assert page.locator("h1").inner_text() == "63 documents, 7 layouts"
    assert page.locator(".group").count() == 7 and page.locator(".thumb").count() == BILLS
    page.locator("#mix").click()
    assert page.locator(".pile .thumb").count() == BILLS and page.locator(".group").count() == 0
    page.locator("#mix").click()
    assert page.locator(".group").count() == 7


def test_an_abbreviation_taught_once_holds_everywhere(page, alone):  # noqa: F811
    page.goto(alone)
    before = right(page)
    page.locator(".group").nth(0).click()
    open_value(page, "HTF-0088226", "lines.1.unit_type")
    page.locator("#misread").click()
    page.get_by_label("“SKD” means Skid").check()
    page.locator('input[name=scope][value=all]').check()
    page.get_by_text(f"Tried on {BILLS} documents").wait_for()
    page.locator("#approve").click()
    page.locator('[data-path="lines.1.unit_type"] .vs', has_text="Right").wait_for()
    back(page)
    assert right(page) == before + 1 and page.locator("#taught").inner_text() == "1"
    assert "“SKD” means Skid" in page.locator(".taught").inner_text()
    page.get_by_role("button", name="Undo the last change").click()
    assert right(page) == before and page.locator("#taught").inner_text() == "0"


def test_a_rule_that_harms_another_document_cannot_be_approved(page, alone):  # noqa: F811
    """Prepaid when no box is marked is right on five bills and wrong on the one whose mark was not seen."""
    page.goto(alone)
    page.locator(".group").nth(0).click()
    open_value(page, "HTF-0088140", "header.payment_terms")
    page.locator("#misread").click()
    page.get_by_label("When nothing is found here, it is Prepaid").check()
    assert "HTF-0088162" in page.locator(".trial.stop").inner_text() and page.locator("#approve").is_disabled()
    page.get_by_role("button", name="Cancel").click()
    # a person settles that one bill, then the rule is safe
    open_value(page, "HTF-0088162", "header.payment_terms")
    page.locator("#misread").click()
    page.locator("#value").select_option("collect")
    page.get_by_label("Correct only this document").check()
    page.locator("#approve").click()
    open_value(page, "HTF-0088140", "header.payment_terms")
    page.locator("#misread").click()
    page.get_by_label("When nothing is found here, it is Prepaid").check()
    page.locator("#approve").click()
    page.locator('[data-path="header.payment_terms"] .vs', has_text="Right").wait_for()


def test_words_on_the_page_settle_a_yes_or_no(page, alone):  # noqa: F811
    page.goto(alone)
    page.locator(".group").nth(0).click()
    open_value(page, "HTF-0088226", "header.liftgate_delivery")
    page.locator("#misread").click()
    page.locator("#phrase").fill("liftgate required")
    page.locator("#phrase").press("Tab")
    page.locator('input[name=scope][value=all]').check()
    assert "No value turns wrong" in page.locator(".trial").inner_text()
    page.locator("#approve").click()
    page.locator('[data-path="header.liftgate_delivery"] .vs', has_text="Right").wait_for()


def test_a_value_nobody_read_is_pointed_out_on_the_page(page, alone):  # noqa: F811
    """Special instructions were empty on the example, so no rule exists: a person shows where they stand."""
    page.goto(alone)
    page.locator(".group").nth(0).click()
    page.locator(".list button", has_text="HTF-0088226").first.click()
    page.locator(".loosewords button", has_text="Liftgate required").click()
    page.locator("#which").select_option("header.special_instructions")
    page.locator(".trial").wait_for()
    text = page.locator(".trial").inner_text()
    assert "turn right" in text and "No value turns wrong" in text, text
    page.locator("#approve").click()
    page.locator('[data-path="header.special_instructions"] .vs', has_text="Right").wait_for()
    page.get_by_role("tab", name="Rules of this layout").click()
    assert "Special instructions" in page.locator(".rules").inner_text()


def test_a_mistake_on_the_paper_is_asked_not_learned(page, alone):  # noqa: F811
    page.goto(alone)
    before = right(page)
    page.locator(".group").nth(0).click()
    page.locator(".list button", has_text="HTF-0088226").first.click()
    assert "The rows weigh 3,673 lb together, the total says 3,763 lb" in page.locator(".paperbox").inner_text()
    page.get_by_role("button", name="Ask the sender").click()
    page.get_by_text("Waiting for the sender").wait_for()
    page.get_by_role("button", name="Answer received").click()
    page.get_by_text("Answered", exact=True).wait_for()
    back(page)
    assert right(page) == before and page.locator("#taught").inner_text() == "0"


@pytest.mark.parametrize("width", [390, 700, 1360])
def test_nothing_runs_off_the_side(page, alone, width):  # noqa: F811
    page.set_viewport_size({"width": width, "height": 840})
    page.goto(alone)
    page.locator(".group").nth(0).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.locator(".group").nth(2).click()
    page.locator(".v.bad .vb").first.click()
    page.locator("#misread").click()
    assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_the_page_and_the_values_scroll_on_their_own(page, alone):  # noqa: F811
    page.goto(alone)
    page.locator(".group").nth(0).click()
    open_value(page, "HTF-0088226", "lines.2.unit_type")
    page.locator("#misread").click()
    page.locator("#approve").scroll_into_view_if_needed()
    assert page.locator("#name").bounding_box()["y"] >= 0 and page.evaluate("scrollY") == 0


def test_in_the_app_a_rule_is_kept(page, pipeline):  # noqa: F811
    pipeline.jobs.set_meta("layouts:bill_of_lading", board.State().model_dump_json())
    with Server(create_app(pipeline, start_workers=False)) as s:
        page.goto(s.url)
        page.get_by_role("link", name="Layouts").click()
        page.wait_for_url("**/layouts")
        page.locator(".group").nth(0).click()
        page.locator(".paper img").wait_for()
        page.wait_for_function("document.querySelector('.sheet img').naturalWidth > 0")
        open_value(page, "HTF-0088226", "lines.1.unit_type")
        page.locator("#misread").click()
        page.locator("#approve").click()
        page.locator('[data-path="lines.1.unit_type"] .vs', has_text="Right").wait_for()
        page.goto(s.url + "/layouts")
        page.locator(".groups").wait_for()
        assert page.locator("#taught").inner_text() == "1"
        kept = json.loads(pipeline.jobs.get_meta("layouts:bill_of_lading"))
        assert kept["history"][0]["after"] == kept["history"][0]["before"] + 1 and kept["history"][0]["by"]
        page.get_by_role("link", name="Approve").click()  # and back to the queue
        page.wait_for_url(s.url + "/")
