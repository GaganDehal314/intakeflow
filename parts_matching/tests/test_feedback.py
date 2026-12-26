"""A reviewer's instruction: understood, tried out, used, and kept from doing harm."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from intakeflow.config import AgentModel
from intakeflow.llm import FakeLLM

from partsmatch.decide import Request
from partsmatch.families import load_rulebook
from partsmatch.feedback import Instruction, Memory, check_effects, rebuilt, suggest, trial, understand, values_in_use, with_instructions

LINE = "HX HD CS 3/8-16 X 1 G8 GOLDPLATE"


def test_a_word_the_company_teaches(matcher, catalog):
    assert matcher.decide(Request(LINE)).status == "ask" or matcher.decide(Request(LINE)).status == "confirm"
    i = Instruction("GOLDPLATE is what they call yellow zinc", "screw", effects=[{"do": "means", "phrase": "GOLDPLATE", "facts": {"finish": "yellow zinc"}}], example={"text": LINE, "item": "F-1001"})
    r = trial(matcher, catalog.book, [], i, [(Request("3/8-16 x 1 hhcs gr 8 yz"), "F-1001")])
    assert r["ok"] and r["example"]["right"] and r["checked"] == 1
    d = rebuilt(matcher, with_instructions(catalog.book, [i])).decide(Request(LINE))
    assert (d.status, d.item.number, d.part.used) == ("sure", "F-1001", [i.id])


def test_an_instruction_for_one_customer_stays_with_that_customer(matcher, catalog):
    i = Instruction("their hex bolts are grade 5 zinc", "screw", "C1", [{"do": "assume", "fact": "grade", "value": "5", "when": {"kind": "hex cap screw"}}, {"do": "assume", "fact": "finish", "value": "zinc", "when": {"kind": "hex cap screw"}}])
    m = rebuilt(matcher, with_instructions(catalog.book, [i]))
    d = m.decide(Request("3/8-16 x 1 hex bolt", customer="C1"))
    assert (d.status, d.item.number) == ("sure", "F-1004") and d.assumed == ["grade 5", "material steel", "finish zinc"]
    assert m.decide(Request("3/8-16 x 1 hex bolt", customer="C2")).status == "ask"
    # what they do write still wins
    assert m.decide(Request("3/8-16 x 1 hex bolt gr 8 yellow zinc", customer="C1")).item.number == "F-1001"


def test_an_instruction_that_turns_a_confirmed_match_is_refused(matcher, catalog):
    i = Instruction("ZP is yellow zinc and grade 8", "screw", effects=[{"do": "means", "phrase": "PLTD", "facts": {"finish": "yellow zinc"}}])
    done = [(Request("3/8-16 x 1 hex cap screw pltd"), "F-1004"), (Request("hhcs 3/8-16x1 g8 pltd"), "F-1099")]
    r = trial(matcher, catalog.book, [], i, done)
    assert not r["ok"] and r["breaks"][0]["would_be"] == "F-1001"


def test_always_ask(matcher, catalog):
    i = Instruction("always ask for the thread on hex bolts M10", "screw", effects=[{"do": "ask", "fact": None, "when": {"size": "M10"}, "question": "Partly or fully threaded?"}])
    m = rebuilt(matcher, with_instructions(catalog.book, [i]))
    d = m.decide(Request("M10 x 40 hex cap screw 8.8 zinc"))
    assert (d.status, d.question) == ("confirm", "Partly or fully threaded?")


def test_a_new_name_for_a_product(matcher, catalog):
    i = Instruction("a snap link is a connecting link", "chain", effects=[{"do": "means", "phrase": "SNAP LINK", "facts": {"kind": "connecting link"}}])
    assert rebuilt(matcher, with_instructions(catalog.book, [i])).decide(Request("snap link no 40")).item.number == "C-6003"


def answer(**kw):
    return FakeLLM(lambda *a: {"effects": [], "understood": "", "problem": None, **kw})


def test_the_sentence_becomes_effects(catalog):
    e = {"do": "means", "phrase": "GOLDPLATE", "facts": [{"fact": "finish", "value": "yellow zinc"}], "fact": None, "value": None, "when": [], "question": None}
    i = understand(answer(effects=[e], understood="GOLDPLATE is read as yellow zinc."), AgentModel(), catalog, Instruction("gold plate = yellow zinc", "screw", example={"text": LINE, "item": "F-1001"}))
    assert i.effects == [{"do": "means", "phrase": "GOLDPLATE", "facts": {"finish": "yellow zinc"}}] and i.understood


@pytest.mark.parametrize("effect, says", [
    ({"do": "means", "phrase": "GOLD", "facts": {"colour": "gold"}}, "no characteristic"),
    ({"do": "means", "phrase": "GOLD", "facts": {"finish": "gold leaf"}}, "is not a finish"),
    ({"do": "means", "phrase": "G", "facts": {"finish": "zinc"}}, "two characters"),
    ({"do": "assume", "fact": "grade", "value": None}, "what to assume"),
])
def test_effects_the_family_does_not_know_are_refused(catalog, effect, says):
    with pytest.raises(ValueError, match=says):
        check_effects(catalog.book.families["screw"], values_in_use(catalog, "screw"), [effect])


def test_a_suggestion_without_a_model(catalog):
    s = suggest(catalog, LINE, "F-1001")
    assert s["effects"] == [{"do": "means", "phrase": "GOLDPLATE", "facts": {"finish": "yellow zinc"}}]
    assert suggest(catalog, "3/8-16 x 1 hhcs zinc", "F-1004")["effects"][0] == {"do": "assume", "fact": "grade", "value": "5", "when": {"kind": "hex cap screw"}}


def test_memory(tmp_path):
    m = Memory(sa.create_engine(f"sqlite:///{tmp_path}/x.db"))
    i = Instruction("x", "screw", status="active")
    m.save(i)
    i.status = "off"
    m.save(i)
    assert m.get(i.id).status == "off" and m.all("active") == [] and len(m.all()) == 1
    for _ in range(2):
        m.confirm(Request("a"), "F-1", "me", "job:0")
    assert m.confirmed() == [(Request("a"), "F-1")]


def test_every_family_file_is_complete():
    book = load_rulebook()
    assert len(book.families) == 14
    for f in book.families.values():
        assert len(f.instructions) > 150 and all(s.get("ask") and s.get("label") for s in f.facts.values())
        for a in f.assume:
            assert a["fact"] in f.facts
