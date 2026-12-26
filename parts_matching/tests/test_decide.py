"""What passes, what is asked, and what never happens: a match while one fact disagrees."""

from __future__ import annotations

import pytest

from partsmatch.decide import Request


def go(matcher, text="", **kw):
    return matcher.decide(Request(description=text, **kw))


@pytest.mark.parametrize("text, item", [
    ("3/8-16 x 1 hex cap screw grade 8 yellow zinc", "F-1001"),
    ("SCREW HEX CAP .375-16 X 1.00 GR.8 YEL ZN", "F-1001"),
    ("hex bolt, grade 8, 3/8-16 x 1 1/4\", yellow zinc plated", "F-1002"),
    ("3/8 UNF x 1 hhcs gr 8 yzp", "F-1003"),
    ("3/8-16x1 hex head cap screw stainless 316", "F-1005"),
    ("A2 stainless hex bolt 3/8-16 x 1", "F-1006"),
    ("1/4-20 x 3/4 socket head cap screw alloy", "F-1010"),  # no finish written: black oxide
    ("M10 x 40 hex cap screw 8.8 zinc", "F-1020"),  # no pitch written: coarse
    ("nylock 3/8-16 grade 5 zinc", "N-2002"),
    ("6206 LLU bearing SKF", "B-4005"),
    ("Double sealed ball bearing 30x62x16 SKF", "B-4005"),
    ("#40 chain, 10 foot box", "C-6001"),
    ("master link for 40 chain", "C-6003"),
    ("1/2\" black malleable 90 elbow class 150", "P-7001"),
    ("AS568-214 buna-n o-ring", "O-8001"),
])
def test_the_same_part_in_other_words(matcher, text, item):
    d = go(matcher, text)
    assert (d.status, d.item and d.item.number) == ("sure", item), d.reason


@pytest.mark.parametrize("text, wrong", [
    ("Hex cap screw 3/8-16 x 1 grade 2 zinc", "F-1004"),  # the word matcher scored this 96% against grade 5
    ("3/8-16 x 1-1/2 hex cap screw grade 8 yellow zinc", "F-1001"),
    ("6205-2RS C3 SKF", "B-4001"),
    ("40H chain 10 ft", "C-6001"),
    ("BX68", "V-5001"),
    ("1/2 90 elbow 300# black malleable", "P-7001"),
    ("O-ring -214 EPDM", "O-8001"),
    ("3/8-16 x 1 hex cap screw grade 8 yellow zinc left hand thread", "F-1001"),
])
def test_one_fact_that_disagrees_is_enough(matcher, text, wrong):
    d = go(matcher, text)
    assert d.item is None or d.item.number != wrong
    assert d.status != "sure" or d.item.number != wrong


def test_a_missing_fact_is_asked_for_with_the_choices_in_stock(matcher):
    d = go(matcher, "3/8-16 x 1 hex cap screw")
    assert d.status == "ask" and d.item is None
    assert "Which grade? We have 5, 8." in d.question
    d = go(matcher, "3/8 flat washer zinc")
    assert d.question == "SAE or USS pattern? We have SAE, USS."


def test_a_bare_bearing_number_is_not_taken_for_the_open_one(matcher):
    d = go(matcher, "6205 bearing")
    assert d.status == "ask" and "Open, shielded (ZZ) or sealed (2RS)?" in d.question


def test_the_only_item_in_stock_is_proposed_not_passed(matcher):
    d = go(matcher, "3/8-16 nylock nut")
    assert (d.status, d.item.number) == ("confirm", "N-2002") and "grade" in d.reason


def test_an_unread_word_stops_the_line(matcher):
    d = go(matcher, "3/8-16 x 1 hex cap screw grade 8 yellow zinc drilled")
    assert d.status == "confirm" and "DRILLED" in d.reason and d.needs_model


def test_another_maker_is_an_offer(matcher):
    d = go(matcher, "FAG 6206-2RS")
    assert d.status == "ask" and d.question == "Would you accept SKF instead of FAG?"


def test_the_usual_material_is_proposed_but_not_taken_when_others_are_in_stock(matcher):
    d = go(matcher, "1/4-20 x 3/4 socket head cap screw")
    assert (d.status, d.item.number) == ("confirm", "F-1010") and "stainless" in d.question
    d = go(matcher, "3/8 x 1 hex cap screw grade 8 yellow zinc")  # coarse is usual, fine is in stock as well
    assert (d.status, d.item.number) == ("confirm", "F-1001") and "F-1003" in [i.number for i in d.options]
    assert go(matcher, "3/8 x 1 hex cap screw grade 5 zinc").status == "sure"  # only coarse in stock


def test_same_bearing_from_two_makers_uses_what_was_bought_before(matcher):
    assert go(matcher, "6205-2RS bearing").status == "ask"
    d = go(matcher, "6205-2RS bearing", customer="C1")
    assert (d.status, d.how, d.item.number) == ("confirm", "history", "B-4001")


def test_numbers(matcher):
    assert go(matcher, our_number="f1001").item.number == "F-1001"
    assert go(matcher, "hex bolt", their_number="88104", customer="C1").item.number == "F-1001"
    assert go(matcher, "hex bolt", their_number="88104", customer="C2").status != "sure"  # somebody else's number
    d = go(matcher, "91247A624 hex cap screw 3/8-16 x 1 grade 5 zinc")
    assert (d.status, d.how, d.item.number) == ("sure", "cross reference", "F-1004")
    assert go(matcher, "Proto J6006C click torque wrench").item.number == "X-9001"


def test_a_number_that_contradicts_the_description_is_never_passed(matcher):
    d = go(matcher, "hex cap screw 3/8-16 x 1 grade 5 zinc", our_number="F-1001")
    assert d.status == "ask" and "grade 8 instead of 5" in d.reason
    assert [i.number for i in d.options][:2] == ["F-1001", "F-1004"]


def test_an_unknown_number_beside_a_good_description_is_shown(matcher):
    d = go(matcher, "hex cap screw 3/8-16 x 1 grade 5 zinc", our_number="F-7777")
    assert d.status == "confirm" and "F-7777" in d.reason
    assert go(matcher, "sealed bearing", maker="SKF", maker_number="6206-2RS").status == "sure"  # this number only repeats the facts


def test_a_product_without_instructions_is_never_passed_on_wording(matcher):
    d = go(matcher, "click torque wrench 1/2 drive 30-150 ft-lb")
    assert d.status == "ask" and d.needs_model and d.options[0].number == "X-9001"


def test_nearest_items_say_what_differs(matcher):
    d = go(matcher, "3/8-16 x 1 hex cap screw grade 2 zinc")
    assert d.status == "none"
    assert d.differences["F-1004"] == "grade 5 instead of 2"
