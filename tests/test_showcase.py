"""The buyer's page is built from recorded readings, so it can be checked without a model."""

import json
import re

import pytest

from intakeflow.demo import sample_sets
from intakeflow.showcase import build_page

PACKS = [name for name, (_, cases) in sample_sets().items() if cases.with_name("showcase.yaml").exists()]


@pytest.mark.parametrize("pack", PACKS)
def test_page(pack):
    page = build_page(pack)
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S)[1])
    shell = page.replace(json.dumps(data, ensure_ascii=False).replace("</", "<\\/"), "")
    assert not re.search(r"\[\[[A-Za-z_.]+\]\]", shell), "a placeholder was left"
    t = data["totals"]
    assert t["through"] + t["stopped"] == t["documents"] == len(data["docs"]) and t["silent"] == 0
    assert data["stops"] and all(s["why"] for s in data["stops"]), "every stop needs its words in showcase.yaml"
    featured = [d for d in data["docs"] if d["story"]]
    assert len(featured) >= 6 and data["docs"][0]["story"]
    for d in data["docs"]:
        assert d["pages"] and d["fields"] and d["lines"] and d["output"]
        assert (d["status"] == "needs_review") == any(f["severity"] == "error" for f in d["flags"])


def test_the_pages_for_sap_and_business_central_show_the_request():
    for pack, first in {"food_orders": "POST A_SalesOrder", "travel_retail_orders": "POST salesOrders"}.items():
        if pack in PACKS:
            assert f'"output": "{first}' in build_page(pack)
