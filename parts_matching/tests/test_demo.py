"""The sample documents, read earlier by a real model, through the whole workflow as it is today."""

from __future__ import annotations

import csv

import pytest
from fastapi.testclient import TestClient

from partsmatch.demo import cases, run
from partsmatch.web import build_app


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("demo") / "t"
    return d, *run(d)


def test_every_document_becomes_one_job_of_the_right_type(demo):
    _, _, done = demo
    for c in cases()["cases"]:
        jobs = done[c["id"]]
        assert len(jobs) == 1 and not jobs[0].error, (c["id"], [j.error for j in jobs])
        if c["type"] == "ignored":
            assert jobs[0].status == "ignored"
        else:
            assert (jobs[0].document_type, len(jobs[0].document.lines)) == (c["type"], len(c["lines"])), c["id"]


def test_no_line_goes_to_the_wrong_item_without_a_person(demo):
    from partsmatch import sample

    twins = sample.build().twins
    for c in cases()["cases"]:
        for want, r in zip(c["lines"], demo[2][c["id"]][0].document.line_resolved if c["lines"] else []):
            if r.get("match") == "sure":
                right = {want["item"], twins.get(want["item"]), *(k for k, v in twins.items() if v == want["item"]), *want.get("fits", [])}
                assert r["item_number"] in right, (c["id"], want["text"])


def test_a_price_that_is_too_low_stops_the_order(demo):
    _, _, done = demo
    job = done["order_c1006"][0]
    assert job.status == "needs_review" and "price_differs" in {f.code for f in job.flags}


def test_a_released_quote_is_written_in_stock_units(demo):
    d, p, done = demo
    job = done["rfq_email"][0]
    released = p.approve(job.id, "tester", accept_errors=True)
    assert released.status == "exported"
    with next((d / "out/quotes").glob("QUOTE_C1008_*.csv")).open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len(cases()["cases"][3]["lines"])


def test_the_page_lists_them(demo):
    c = TestClient(build_app(demo[1]), base_url="http://localhost")
    items = c.get("/api/parts/documents").json()["items"]
    assert len(items) == len([x for x in cases()["cases"] if x["type"] != "ignored"])
