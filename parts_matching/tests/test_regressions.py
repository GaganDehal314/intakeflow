"""Lines that were once matched wrong, or read wrong without anybody being told. Each stays here."""

from __future__ import annotations

import pytest

from partsmatch.catalog import Catalog
from partsmatch.decide import Matcher, Request
from partsmatch.families import load_rulebook

ROWS = {
    "P1": "STREET ELL 90 1-1/2 150# GALV MI THRD", "P2": "ELBOW 90 1/2 150# BLK MI THRD", "P3": "ELBOW 90 1/2 150# 304SS THRD", "P4": "ELBOW 90 1/2 150# GALV MI THRD",
    "N1": "Hex Nut 1/4-20 316 Stainless", "N2": "Hex Nut 1/4-20 18-8 Stainless", "N3": "NUT CPLG 3/8-16 ZP", "S1": "SPROCKET 40B12 5/8 FB", "S2": "SPROCKET 40B12 3/4 FB",
    "T1": "SCREW, SELF DRILLING, #10-16 X 1, HEX WASHER HD, ZINC", "C1": "LINK, CONNECTING, #40", "H1": "HHCS 3/8-16X1 GR5 ZP", "H2": "HHCS 3/8-16X1 GR8 YZ",
}


@pytest.fixture(scope="module")
def read():
    m = Matcher(Catalog.build([{"item_number": k, "description": v} for k, v in ROWS.items()], load_rulebook()), {})
    return lambda text: m.decide(Request(text))


def test_half_inch_is_not_explained_by_one_and_a_half(read):
    d = read("street elbow 1/2")
    assert d.status != "sure" and (d.item is None or d.item.number != "P1")


@pytest.mark.parametrize(("text", "number"), [
    ("1/4-20 316 stainless hex nut", "N1"), ("40B12 5/8 FB sprocket", "S1"), ("SELF DRILLING SCREW #10-16 X 1 HEX WASHER HD ZINC", "T1"), ("NUT CPLG 3/8-16 ZP", "N3"), ("LINK CONNECTING #40", "C1"),
    ("elbow 1/2 blk mi 90 150#", "P2"),
])
def test_read_in_full(read, text, number):
    d = read(text)
    assert (d.status, d.item and d.item.number, d.part.unread) == ("sure", number, [])


def test_grade_2_never_becomes_grade_5(read):
    d = read("3/8-16 x 1 hex cap screw grade 2 zinc")
    assert d.status == "none" and d.item is None


def test_a_length_on_a_nut_is_not_dropped_in_silence(read):
    d = read('1/4-20 x 2" 316 stainless hex nut')
    assert d.status != "sure"


def test_a_finish_rules_out_the_material_that_never_has_it(read):
    d = read("elbow 1/2 blk 90 150#")
    assert [i.number for i in d.options if "P3" == i.number] == [] and (d.item is None or d.item.number == "P2")
    d = read("elbow 1/2 90 304 stainless galvanized")
    assert d.status != "sure"
