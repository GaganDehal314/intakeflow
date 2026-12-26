"""The command line and the made-up company it creates."""

from __future__ import annotations

import csv

import pytest
from typer.testing import CliRunner

from partsmatch import sample
from partsmatch.cli import app

run = CliRunner().invoke


@pytest.fixture(scope="module")
def company(tmp_path_factory):
    d = tmp_path_factory.mktemp("co") / "company"
    r = run(app, ["init", str(d)])
    assert r.exit_code == 0, r.output
    return d


def test_init_refuses_a_folder_that_is_in_use(company):
    r = run(app, ["init", str(company)])
    assert r.exit_code == 2 and "empty" in r.output  # the message is wrapped to the width of the terminal


def test_check_reports_families_and_doubles(company):
    r = run(app, ["check", "-c", str(company / "config.yaml")])
    assert r.exit_code == 0, r.output
    assert "more than once" in r.output and "bearing" in r.output


def test_match_explains_itself(company):
    c = ["-c", str(company / "config.yaml")]
    r = run(app, ["match", "3/8-16 x 1 hex cap screw grade 5 zinc", *c])
    assert r.exit_code == 0 and r.output.startswith("sure"), r.output
    r = run(app, ["match", "3/8-16 x 1 hex cap screw", *c])
    assert r.output.startswith("ask") and "ask:" in r.output, r.output


def test_an_empty_company_starts_with_headings_and_works_with_items_alone(tmp_path):
    d = tmp_path / "e"
    assert run(app, ["init", str(d), "--empty"]).exit_code == 0
    assert (d / "reference/stock.csv").read_text(encoding="utf-8").splitlines() == ["item_number,warehouse,bin,on_hand,reserved"]
    (d / "reference/items.csv").write_text("item_number,description\nA1,HHCS 3/8-16X1 GR5 ZP\nA2,BRG 6205-2RS\n", encoding="utf-8")
    r = run(app, ["check", "-c", str(d / "config.yaml")])
    assert r.exit_code == 0 and "2 items; 2 in 2 families" in r.output, r.output
    r = run(app, ["match", "3/8-16 x 1 hex cap screw gr 5 zinc", "-c", str(d / "config.yaml")])
    assert r.output.startswith("sure: A1"), r.output


def test_the_made_up_records_are_consistent(company):
    co = sample.build()
    numbers = {r["item_number"] for r in co.tables["items"]}
    assert len(numbers) == len(co.tables["items"]) > 3000
    for table in ("customer_items", "supplier_items", "cross_references", "customer_prices", "stock", "history"):
        assert {r["item_number"] for r in co.tables[table]} <= numbers, table
    assert sample.build().tables == co.tables  # the same every time
    with (company / "reference/items.csv").open(encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == len(numbers)
