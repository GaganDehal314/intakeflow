"""The dashboards are built from recorded readings, so their figures can be checked against the evaluation and by hand."""

import json
import re

import pytest

from intakeflow.dashboard import build_dashboard, collect
from intakeflow.demo import sample_sets
from intakeflow.showcase import collect as showcase

PACKS = [name for name, (_, cases) in sample_sets().items() if cases.with_name("showcase.yaml").exists()]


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
    assert "cost" not in data and not any("cost" in d for d in docs), "what the model costs us is not the buyer's business"


def test_amounts_in_question_worked_out_by_hand():
    assert _stake(collect("invoice_matching")["docs"]) == {
        "billed_more_than_received": 1396.0,  # 800 pieces at 1.46, 20 pieces at 11.40
        "price_above_order": 201.0, "order_line_not_found": 45.0, "vat_rate": 662.4,
        "cash_discount_lost": 22.44,  # one percent of 2,243.75
        "net_total_wrong": 90.0, "duplicate_invoice": 6012.0}
    assert _stake(collect("long_orders")["docs"]) == {"list_price_old": 249.6, "discount_differs": 62.4}


def test_discount_deadlines():
    parts = {d["number"]: d["parts"] for d in collect("invoice_matching")["docs"] if not d["copy"]}
    assert parts["RV-261204"] == [["2026-12-22", 143.09]]  # 8 December and 14 days, 2% of 7,154.28
    assert parts["BR/11890"] == []  # no discount agreed with this supplier


def test_page_has_no_placeholder_left():
    page = build_dashboard("travel_retail_orders")
    shell = re.sub(r'<script id="data".*?</script>', "", page, flags=re.S)
    assert not re.search(r"\[\[[A-Za-z_.]+\]\]", shell)
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S)[1])
    assert {d["unit"] for d in data["docs"]} == {"$", "€"}
