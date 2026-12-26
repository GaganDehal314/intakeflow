"""Matching, validation rules, export formatting and config validation."""

from __future__ import annotations

import pytest
from conftest import TEMPLATE, write_config

from intakeflow.agents.export import _format_value
from intakeflow.config import OutputColumn, load_config
from intakeflow.reference import ReferenceStore, address_score, run_matcher


@pytest.fixture
def refs():
    cfg = load_config(TEMPLATE / "config.yaml")
    store = ReferenceStore(cfg)
    store.load()
    return cfg, store


def _m(cfg, name):
    return next(m for m in cfg.reference.matchers if m.name == name)


def test_customer_by_alias_and_by_email_domain(refs):
    cfg, store = refs
    ctx = {"header": {"customer_name": "MISCO", "bill_to": None}, "meta": {"sender_domain": ""}}
    r = run_matcher(store, _m(cfg, "customer"), ctx)
    assert r.status == "matched" and r.chosen.row["customer_id"] == "C10045"

    ctx = {"header": {"customer_name": None}, "meta": {"sender_domain": "summithw.com"}}
    r = run_matcher(store, _m(cfg, "customer"), ctx)
    assert r.status == "matched" and r.chosen.row["customer_id"] == "C10112"


def test_unknown_customer_is_not_force_matched(refs):
    cfg, store = refs
    ctx = {"header": {"customer_name": "Pacific Northwest Lumber"}, "meta": {"sender_domain": "pnwl.com"}}
    r = run_matcher(store, _m(cfg, "customer"), ctx)
    assert r.status in ("no_match", "ambiguous") and r.chosen is None


def test_ship_to_scoped_by_customer(refs):
    cfg, store = refs
    # Same street exists for two customers' rows? scope keeps us inside C10078
    ctx = {"header": {"ship_to": {"line1": "3300 Airport Hwy", "city": "Toledo", "state": "OH", "postal_code": "43614"}},
           "resolved": {"customer_id": "C10078"}}
    r = run_matcher(store, _m(cfg, "ship_to"), ctx)
    assert r.chosen.row["ship_to_id"] == "ST02"


def test_address_score_normalizes_abbreviations():
    row = {"a": "4200 W Lake St", "c": "Chicago", "s": "IL", "z": "60624"}
    doc = {"line1": "4200 West Lake Street", "city": "CHICAGO", "state": "Illinois", "postal_code": "60624-1234"}
    assert address_score(doc, row, ["a", "c", "s", "z"]) > 0.95
    doc_wrong = {**doc, "line1": "4800 W Lake St", "postal_code": "60644"}
    assert address_score(doc_wrong, row, ["a", "c", "s", "z"]) < 0.7


def test_address_score_finds_the_street_on_either_line():
    row = {"a": "Airport North Road 12", "c": "Nairobi"}
    doc = {"name": "Savanna Airport Retail", "line1": "AIRSIDE STORE", "line2": "Airport North Road 12", "city": "Nairobi"}
    assert address_score(doc, row, ["a", "c"]) == 1.0
    assert address_score({**doc, "line2": "Harbour Lane 4"}, row, ["a", "c"]) < 0.7
    # A suite on the second line does not pull a good first line down, and a wrong house number still counts.
    row = {"a": "88 Ridge Road", "c": "Denver"}
    assert address_score({"line1": "88 Ridge Rd", "line2": "Suite 4", "city": "Denver"}, row, ["a", "c"]) == 1.0
    assert address_score({"line1": "Receiving", "line2": "14 Ridge Rd", "city": "Denver"}, row, ["a", "c"]) < 0.8


def test_item_customer_part_requires_customer_scope(refs):
    cfg, store = refs
    line = {"customer_part_number": "MIS-77813", "vendor_item_number": None, "description": None, "resolved": {}}
    ok = run_matcher(store, _m(cfg, "item"), {"resolved": {"customer_id": "C10045"}}, line)
    assert ok.chosen.row["item_number"] == "NT-1420-SS"
    other = run_matcher(store, _m(cfg, "item"), {"resolved": {"customer_id": "C10078"}}, line)
    assert other.chosen is None


def test_uom_alias(refs):
    cfg, store = refs
    for raw, code in [("each", "EA"), ("Ctn", "CS"), ("BOXES", "BX")]:
        r = run_matcher(store, _m(cfg, "uom"), {}, {"uom": raw})
        assert r.chosen.row["uom_code"] == code
    assert run_matcher(store, _m(cfg, "uom"), {}, {"uom": "pallet"}).chosen is None


def test_format_value():
    assert _format_value(OutputColumn(name="d", format="%m/%d/%Y"), "2026-03-04") == "03/04/2026"
    assert _format_value(OutputColumn(name="p", format=".2f"), 3) == "3.00"
    assert _format_value(OutputColumn(name="m", map={"collect": "COL", "*": ""}), "weird") == ""
    assert _format_value(OutputColumn(name="t", transform=["upper", "truncate:3"]), "ups ground") == "UPS"
    assert _format_value(OutputColumn(name="c", value="SO"), None) == "SO"


def test_config_errors_are_caught(tenant):
    def bad(raw):
        raw["reference"]["matchers"][0]["strategies"][0]["table"] = "nope"

    write_config(tenant / "config.yaml", bad)
    with pytest.raises(Exception, match="unknown table"):
        load_config(tenant / "config.yaml")


def test_env_expansion(tenant, monkeypatch):
    def use_env(raw):
        raw["tenant"] = "${TENANT_NAME:-fallback}"

    write_config(tenant / "config.yaml", use_env)
    assert load_config(tenant / "config.yaml").tenant == "fallback"
    monkeypatch.setenv("TENANT_NAME", "Acme")
    assert load_config(tenant / "config.yaml").tenant == "Acme"


def test_invoice_template_loads():
    cfg = load_config(TEMPLATE.parent / "invoice" / "config.yaml")
    assert cfg.outputs["vendor_invoice"].layout == "header_detail"


def test_goods_are_not_accepted_on_wording_when_a_number_differs(refs):
    """Grade 2 and grade 5 are 96% alike as text, and not the same bolt."""
    from intakeflow.config import Matcher

    _, store = refs
    store.tables["bolts"] = [{"n": "A", "text": "Hex cap screw 3/8-16 x 1 zinc plated steel, grade 5"}]
    m = Matcher.model_validate({"name": "item", "level": "line", "strategies": [
        {"name": "words", "table": "bolts", "keys": [{"field": "line.description", "columns": ["text"], "method": "fuzzy"}], "set": {"item": "n"}}]})
    ctx = {"header": {}, "resolved": {}, "meta": {}}
    assert run_matcher(store, m, ctx, {"description": "Hex cap screw 3/8-16 x 1, grade 5, zinc plated steel"}).status == "matched"
    r = run_matcher(store, m, ctx, {"description": "Hex cap screw 3/8-16 x 1, grade 2, zinc plated steel"})
    assert r.status == "ambiguous" and r.candidates[0].score >= m.accept_threshold  # a person, or the model, looks at it
