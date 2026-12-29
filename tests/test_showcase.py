"""The demo for a buyer is built from recorded readings, so it can be checked without a model."""

import json
import re
from functools import cache

import pytest

from intakeflow.demo import sample_sets
from intakeflow.showcase import _say, build_page

PACKS = [name for name, (_, cases) in sample_sets().items() if cases.with_name("showcase.yaml").exists()]
MODELS = re.compile(r"\b(claude|opus|sonnet|haiku|anthropic)\b", re.I)


@pytest.fixture(autouse=True)
def _quick(no_recogniser):
    pass


@cache
def page(pack):
    html = build_page(pack)
    found = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    return html[: found.start(1)] + html[found.end(1):], json.loads(found[1])


@pytest.mark.parametrize("pack", PACKS)
def test_page(pack):
    shell, data = page(pack)
    assert not re.search(r"\[\[[A-Za-z_.]+\]\]", shell), "a placeholder was left"
    t = data["totals"]
    assert t["through"] + t["stopped"] == t["documents"] == len(data["docs"])
    assert bool(data["strength"]) == (t["right"] < t["values"]), "where a value was wrong, the page says what was right"
    assert len([d for d in data["docs"] if d["story"]]) >= 6 and data["docs"][0]["story"]
    for d in data["docs"]:
        assert d["pages"] and d["thumb"] and d["fields"] and d["lines"] and d["read"] > 0
        assert (d["status"] == "needs_review") == bool(d["questions"]) and bool(d["output"]) != bool(d["questions"])


@pytest.mark.parametrize("pack", PACKS)
def test_the_first_document_is_messy_and_asks_something(pack):
    d = page(pack)[1]["docs"][0]
    assert d["questions"] and d["arrived"] != "PDF with text" or len(d["lines"]) > 30


@pytest.mark.parametrize("pack", PACKS)
def test_every_answer_leads_to_an_entry(pack):
    for d in page(pack)[1]["docs"]:
        for q in d["questions"]:
            assert q["who"].startswith("The ") or q["who"] == "Accounts payable"
            assert q["ask"].endswith("?") and all(q["paper"]) and all(q["ours"]) and q["why"]
            assert [c["do"] for c in q["choices"]][-2:] == ["accept", "back"]
            assert "{" not in json.dumps([q["ask"], q["paper"], q["ours"], [c["label"] for c in q["choices"]]])
        if d["questions"]:
            assert len(d["ends"]) >= 1 and all(e["output"] for e in d["ends"].values())
            assert d["ends"][" ".join("accept" for _ in d["questions"])]["changed"] == {}
            for picks, e in d["ends"].items():
                assert bool(e["changed"]) == ("fix" in picks)


@pytest.mark.parametrize("pack", PACKS)
def test_a_client_sees_no_model_and_no_running_cost(pack):
    shell, data = page(pack)
    words = {k: v for k, v in data.items() if k != "docs"}
    assert not MODELS.search(shell.replace("claude:search", "").replace("self.claude", "")) and not MODELS.search(json.dumps(words))
    assert "cost" not in data["totals"] and "a document" not in json.dumps(data.get("public"))


@pytest.mark.parametrize("pack", PACKS)
def test_the_page_leads_with_what_is_proven_and_says_that_it_shows_samples(pack):
    shell, data = page(pack)
    words = shell + json.dumps({k: data[k] for k in ("title", "intro", "notes", "strength", "public", "pilot")})
    assert not re.search(r"simulated|not yet|untested|first run|has not been|surprises", words)
    assert "samples made for this demonstration" in data["notes"][0]


def test_the_pages_for_sap_and_business_central_show_the_request():
    for pack, first in {"food_orders": "POST A_SalesOrder", "travel_retail_orders": "POST salesOrders"}.items():
        if pack in PACKS:
            assert all((e["output"].startswith(first)) for d in page(pack)[1]["docs"] for e in d["ends"].values())


def test_sentences_are_filled_in_with_figures_a_reader_expects():
    env = {"line": {"unit_price": 4.6, "discount_pct": 12.0, "quantity": 4000}, "own": {"fabrics": "F1|F2|F3"}}
    assert _say("{line['unit_price']|2} at {line['discount_pct']}% for {line['quantity']}", env) == "4.60 at 12% for 4,000"
    assert _say("{own['fabrics'].split('|')}, or just {own['fabrics'].split('|')[0]}", env) == "F1, F2 or F3, or just F1"
