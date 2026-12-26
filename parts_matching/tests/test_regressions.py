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


# Learned from the held-out lines of the blind test (written by a model that never saw this code).
MORE = {
    "PN1": "NIPPLE 3/4 X 4 SCH40 BLK STL", "PN2": "NIPPLE 3/4 X 4 SCH40 GALV STL", "L1": "LAG SCR HEX HD 3/8 X 3 ZP", "V1": "V-BELT A62", "V2": "V-BELT AX62 COGGED", "R1": "RLR CHAIN #60 10 FT", "R2": "RLR CHAIN #80 10 FT",
    "K1": "SHCS 1/4-20X3/4 ALLOY BLK OX", "K2": "SHCS 1/4-20X3/4 18-8 SS", "K3": "SHCS 5/16-18X1 ALLOY BLK OX", "M1": "MACH SCR FLAT PHIL 10-24X1/2 ZP", "B1": "BEARING 6205-2RS", "B2": "BEARING 6205-ZZ", "O1": "O-RING -214 NBR 70",
}


@pytest.fixture(scope="module")
def more():
    m = Matcher(Catalog.build([{"item_number": k, "description": v} for k, v in MORE.items()], load_rulebook()), {})
    return lambda text: m.decide(Request(text))


@pytest.mark.parametrize(("text", "number"), [
    ("black steel pipe nipple, Schedule 40, 3/4 inch x 4 inch", "PN1"),  # was read as the size 40-3/4
    ("LAG SCR HEX HD 3/8 X 3 ZP", "L1"),  # HEX HD must not make it a hex cap screw
    ("vee belts a62", "V1"),  # plurals
    ("bearing 6205 with rubber seals on each side", "B1"),
    ("#10-24 x 1/2 FHP machine screw zinc", "M1"),
])
def test_wording_learned_from_the_held_out_lines(more, text, number):
    d = more(text)
    assert (d.status, d.item and d.item.number) == ("sure", number), (d.reason, d.part.facts, d.part.unread)


def test_the_usual_material_is_proposed_not_taken_when_another_is_in_stock(more):
    d = more("socket head cap screw 1/4-20 x 3/4")
    assert d.status != "sure" and {"K1", "K2"} <= {i.number for i in d.options} | {d.item and d.item.number}


@pytest.mark.parametrize("text", ["100ML", "10 FT", "120V", "3/8 IN"])
def test_a_measure_is_not_a_part_number(text):
    """A public catalog of 36,000 items has '100mL' as somebody's part number."""
    rows = [{"item_number": "Z1", "description": "BEAKER GLASS", "manufacturer_part_number": text}, {"item_number": "Z2", "description": "FLASK PLASTIC 100ML"}]
    m = Matcher(Catalog.build(rows, load_rulebook()), {})
    assert m.decide(Request(f"flask plastic {text}")).status != "sure" or m.decide(Request(f"flask plastic {text}")).item.number == "Z2"


def test_a_price_list_needs_no_quantity_column_but_a_known_supplier():
    from partsmatch.sheets import Sheet, kind_of, read_sheets

    doc = read_sheets([Sheet("", [["Quotation Q-1"], ["Part No.", "Description", "Brand", "Net price", "Lead time (days)"], ["X1", "BEARING, BALL, 6205-2RS", "SKF", 9.5, 7]])])
    assert doc and doc.lines[0]["unit_price"].value == 9.5
    kinds = ("quote_request", "purchase_order", "supplier_quote")
    assert kind_of(doc, "Quotation", "", "list.xlsx", True, *kinds) == "supplier_quote"
    assert kind_of(doc, "please quote", "", "list.xlsx", False, *kinds) is None  # not a request without quantities


def test_wording_learned_from_the_full_documents(more):
    d = more("NIPPLE PIPE 4IN LG STL SCH40 GALV")  # the length was taken for the pipe size, and the item "not kept"
    assert d.status != "sure" and d.part.facts["length"] == "4" and "size" not in d.part.facts and "PN2" in {i.number for i in d.options} | {d.item and d.item.number}
    d = more('big wood screws with hex head (lag), 3/8" x 3" long, zinc plated steel')
    assert d.item and d.item.number == "L1"
    assert more("coupling 1-1/4 stainless 304, Class 150").part.facts["pressure"] == "150"


@pytest.mark.parametrize(("title", "field", "value"), [
    ("Continental Bearing Wholesale - quotation Q-88012", "quote_number", "Q-88012"), ("Bid list 26-114", "request_number", "26-114"), ("RFQ #4471 for the plant", "request_number", "4471"),
    ("Please quote the following", "quote_number", None), ("Bid due 5 January", "request_number", None), ("PO BOX 1200", "po_number", None),
])
def test_a_number_in_the_title_of_a_sheet(title, field, value):
    from partsmatch.sheets import Sheet, read_sheets

    doc = read_sheets([Sheet("", [[title], ["Part No", "Description", "Qty"], ["A1", "HEX NUT 3/8-16", 5]])])
    assert (doc.header[field].value if field in doc.header else None) == value


def test_tc_names_the_seal_and_its_lip():
    m = Matcher(Catalog.build([{"item_number": "D", "description": "SEAL, OIL, 25X47X7, DOUBLE LIP, NBR"}, {"item_number": "S", "description": "SEAL, OIL, 25X47X7, SINGLE LIP, NBR"}], load_rulebook()), {})
    d = m.decide(Request("25x47x7 TC seal, buna"))
    assert (d.status, d.item and d.item.number) == ("sure", "D")
    assert m.decide(Request("oil seal 25x47x7 nitrile")).status == "ask"  # no lip was named
