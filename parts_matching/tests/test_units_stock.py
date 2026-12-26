"""Quantities, prices and shelves."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from partsmatch.stock import Shelves
from partsmatch.units import convert, discrepancy, money, number, price_on_document, unit

BOLT = {"uom": "EA", "box_quantity": "100", "case_quantity": "1200"}


@pytest.mark.parametrize("text,want", [("Box of 100", ("BX", D(100))), ("BX/50", ("BX", D(50))), ("100/BX", ("BX", D(100))), ("per C", ("C", None)), ("/M", ("M", None)), ("Pcs.", ("EA", None)),
                                       ("100 pcs", ("C", None)), ("", ("", None)), ("PALLET", ("?", None)), ("ctn", ("CS", None)), ("doz.", ("DZ", None))])
def test_units_as_people_write_them(text, want):
    assert unit(text) == want


@pytest.mark.parametrize("q,uom,item,facts,base", [
    (2, "BX", BOLT, {}, 200), (5, "C", BOLT, {}, 500), ("1.5", "M", BOLT, {}, 1500), (3, "dozen", BOLT, {}, 36), (1, "case", BOLT, {}, 1200), ("1,250", "", BOLT, {}, 1250),
    (50, "FT", {"uom": "EA"}, {"length": "10 ft"}, 5), (100, "ft", {"uom": "FT"}, {}, 100), (2, "yd", {"uom": "FT"}, {}, 6), (4, "HUNDRED", {"uom": "C"}, {}, 4), (250, "EA", {"uom": "C"}, {}, None)])
def test_quantities_in_the_stock_unit(q, uom, item, facts, base):
    got = convert(q, uom, item, facts)
    if base is None:
        assert got.problem
    else:
        assert got.base == base and not got.problem


@pytest.mark.parametrize("q,uom,item,facts,pack,why", [
    (2, "BX", {"uom": "EA"}, {}, None, "does not say how many"), (2, "BX", BOLT, {}, D(50), "they count 50 to the box, you pack 100"), (45, "FT", {"uom": "EA"}, {"length": "10 ft"}, None, "5 would cover it"),
    (3, "LB", BOLT, {}, None, "by the lb"), (5, "M", {"uom": "EA"}, {"length": "10 ft"}, None, "metres or thousands"), ("", "EA", BOLT, {}, None, "no quantity"), (-3, "EA", BOLT, {}, None, "is -3"),
    (30, "EA", BOLT | {"sell_multiple": "25"}, {}, None, "would have to be 50"), (4, "PALLET", BOLT, {}, None, "not known")])
def test_what_cannot_be_converted_is_asked(q, uom, item, facts, pack, why):
    got = convert(q, uom, item, facts, pack)
    assert why in got.problem and got.question


def test_the_line_total_shows_what_the_price_is_for():
    q = convert(500, "EA", BOLT)
    assert price_on_document("12.40", "", q, 500, "62.00", BOLT).each == D("0.124")  # nobody wrote "per C"
    assert price_on_document("12.40", "C", q, 500, None, BOLT).each == D("0.124")
    assert price_on_document("0.124", "", q, 500, "62.00", BOLT).each == D("0.124")
    assert "line total" in price_on_document("12.40", "C", q, 500, "99.00", BOLT).problem
    assert price_on_document("12.40", "", convert(5, "C", BOLT), 5, "62.00", BOLT).each == D("0.124")
    assert price_on_document(None, "", q, 500, "62.00", BOLT).each == D("0.124")
    assert price_on_document(None, "", q, 500, None, BOLT).each is None


def test_a_price_that_is_off():
    assert discrepancy(D("0.125"), D("0.124"), 1) == ""
    assert "about 100 times too high" in discrepancy(D("12.4"), D("0.124"), 1)
    assert "too low" in discrepancy(D("0.124"), D("124"), 1)
    assert discrepancy(D("0.10"), D("0.125"), 1) == "-20.0%"
    assert (money(D("0.124")), money(D("1234.5")), number("$1,234.50"), number("n/a")) == ("$0.124", "$1,234.50", D("1234.50"), None)


ROWS = [{"item_number": "A", "warehouse": "CHI", "bin": "A-01", "on_hand": "100", "reserved": "20"}, {"item_number": "A", "warehouse": "DAL", "bin": "D-07", "on_hand": "500"},
        {"item_number": "B", "warehouse": "DAL", "on_hand": "10"}, {"item_number": "B", "warehouse": "CHI", "on_hand": "8", "reserved": "9"}]


def test_the_customers_warehouse_first_then_the_one_that_has_all():
    s = Shelves(ROWS)
    assert s.allocate([(0, "A", D(80))], "CHI")[0].text == "CHI A-01: 80"
    assert s.allocate([(0, "A", D(81))], "CHI")[0].text == "DAL D-07: 81"
    assert s.allocate([(0, "A", D(50)), (1, "B", D(5))])[0].text == "DAL D-07: 50"  # Dallas fills both lines


def test_split_short_and_promised():
    s = Shelves(ROWS)
    got = s.allocate([(0, "A", D(600))], "CHI", date(2026, 12, 28), {"A": 14})[0]
    assert (got.text, got.short, got.ready) == ("CHI A-01: 80; DAL D-07: 500", 20, date(2027, 1, 11))
    assert s.allocate([(0, "Z", D(1))])[0].as_dict() == {"picks": [], "short": 1, "ready": None}


def test_two_lines_of_one_order_share_the_shelf():
    s = Shelves(ROWS)
    got = s.allocate([(0, "B", D(7)), (1, "B", D(7))])
    assert got[0].short == 0 and got[1].short == 4
    assert s.total("B") == 10  # asking takes nothing
