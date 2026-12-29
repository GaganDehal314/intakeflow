"""The dashboards are built from recorded readings, so their figures can be checked against the evaluation and by hand."""

import json
import re
from functools import cache

import pytest

from intakeflow import dashboard
from intakeflow.demo import sample_sets
from intakeflow.showcase import collect as showcase

PACKS = [name for name, (_, cases) in sample_sets().items() if cases.with_name("showcase.yaml").exists()]
collect = cache(dashboard.collect)


@pytest.fixture(autouse=True)
def _quick(no_recogniser):
    pass


def _stake(docs):
    out = {}
    for d in docs:
        for code, v in d["stake"].items():
            out[code] = round(out.get(code, 0) + v, 2)
    return out


@pytest.mark.parametrize("pack", PACKS)
def test_dashboard_agrees_with_the_demo_page(pack):
    data, other = collect(pack), showcase(pack)["totals"]
    docs = data["docs"]
    assert [len(docs), sum(d["held"] for d in docs), sum(d["checked"] for d in docs), sum(d["right"] for d in docs), data["ignored"]] == [
        other["documents"], other["stopped"], other["values"], other["right"], other["ignored"]]
    for d in docs:
        assert d["held"] == bool(d["reasons"]) and len(d["messages"]) >= len(d["reasons"])
        assert set(d["reasons"]) <= set(data["why"]) and set(d["stake"]) <= set(d["reasons"])
        assert all(v > 0 for v in d["stake"].values())
        assert d["page"].startswith("data:image/jpeg") and d["fields"] and d["sender"]
    assert all(w["why"] for w in data["why"].values()), "every reason needs its words in showcase.yaml"
    assert len({d["sender"].casefold() for d in docs}) == len({d["sender"] for d in docs}), "one spelling per sender"
    assert bool(data["strength"]) == any(d["right"] < d["checked"] for d in docs), "where a value was wrong, the page says what was right"
    assert "cost" not in data and not any("cost" in d for d in docs), "what the model costs us is not the buyer's business"


def test_amounts_in_question_worked_out_by_hand():
    assert _stake(collect("invoice_matching")["docs"]) == {
        "billed_more_than_received": 1969.7,  # 800 at 1.46, 20 at 11.40, 3 at 48.90, 10 at 29.80, 20 at 6.45
        "price_above_order": 616.28,  # 201, 12 at 4.11, 12 at 18.48, 100 at 1.31, 60 at 0.22
        "order_line_not_found": 113.0,  # surcharges of 45 and 68
        "vat_rate": 1337.47,  # 20% of 3,312 and 19% of 3,553
        "cash_discount_lost": 143.65,  # 1% of 2,243.75, 2% of 2,889 and of 3,171.50
        "net_total_wrong": 144.0, "duplicate_invoice": 6012.0}
    assert _stake(collect("long_orders")["docs"]) == {
        "list_price_old": 388.92,  # 249.60, and 6 chairs at 43 less 46%
        "discount_differs": 95.36}


def test_discount_deadlines():
    parts = {d["number"]: d["parts"] for d in collect("invoice_matching")["docs"] if not d["copy"]}
    assert parts["RV-261204"] == [["2026-12-22", 143.09]]  # 8 December and 14 days, 2% of 7,154.28
    assert parts["BR/11890"] == []  # no discount agreed with this supplier


def test_page_has_no_placeholder_left():
    page = dashboard.build_dashboard("travel_retail_orders")
    shell = re.sub(r'<script id="data".*?</script>', "", page, flags=re.S)
    assert not re.search(r"\[\[[A-Za-z_.]+\]\]", shell)
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S)[1])
    assert {d["unit"] for d in data["docs"]} == {"$", "€"}
