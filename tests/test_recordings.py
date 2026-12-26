"""Recording real answers and running the whole pipeline on them again."""

from __future__ import annotations

import json
import shutil
from collections import Counter

import pytest
from conftest import BOLT, SUMMIT_PO, Script

from intakeflow import llm as llm_module
from intakeflow.config import AgentModel
from intakeflow.demo import TEMPLATES, run_demo, sample_sets
from intakeflow.evaluate import run_eval
from intakeflow.llm import FakeLLM, LLMError
from intakeflow.recordings import Recorder, Replayer


def test_record_then_replay_gives_the_same_result(tmp_path, monkeypatch):
    from conftest import text_pdf

    (tmp_path / "a.pdf").write_bytes(text_pdf("a page with enough words on it to count as a text layer"))
    (tmp_path / "cases.yaml").write_text("as_of: 2026-12-22\ncases:\n- id: one\n  file: a.pdf\n  sender: jake@summithw.com\n"
                                         "  expect: {status: exported, fields: {header.po_number: S-1}}\n")
    script = Script().add("purchase_order", SUMMIT_PO, [BOLT])
    monkeypatch.setattr(llm_module, "build_llm", lambda cfg: FakeLLM(script))
    args = (TEMPLATES / "purchase_order" / "config.yaml", tmp_path / "cases.yaml")
    live = run_eval(*args, tmp_path / "live", record=tmp_path / "r.json")
    again = run_eval(*args, tmp_path / "again", replay=tmp_path / "r.json")
    assert live["accuracy"] == again["accuracy"] == 1 and again["provider"] == "replay"


def test_replay_lookup():
    one = {"text": "read this", "type": "text"}
    image = {"type": "image", "source": {"data": "differs by machine"}}
    agent, ask = AgentModel(model="m", effort="low", max_tokens=10), dict(task="extract", system="s", schema={})
    answers = iter([{"n": 1}, {"n": 2}])
    rec = Recorder(FakeLLM(lambda *a: next(answers)))
    rec.case = "a"
    rec.structured(agent=agent, content=[one, image], **ask)
    rec.structured(agent=agent, content=[{**one, "text": "other"}], **ask)
    cases = json.loads(json.dumps(rec.cases))
    r = Replayer(cases)
    r.case = "a"
    assert r.structured(agent=agent, content=[{**one, "text": "other"}], **ask) == {"n": 2}
    assert r.structured(agent=agent, content=[one], **ask) == {"n": 1}
    r = Replayer(cases)
    r.case = "a"  # the prompt was reworded since: call order decides
    assert [r.structured(agent=agent, content=[{**one, "text": f"new {i}"}], **ask)["n"] for i in range(2)] == [1, 2]
    strict = Replayer(cases, exact=True)
    strict.case = "a"
    with pytest.raises(LLMError, match="connect a model"):
        strict.structured(agent=agent, content=[{**one, "text": "new"}], **ask)
    r.case = "someone's own file"
    with pytest.raises(LLMError, match="connect a model"):
        r.structured(agent=agent, content=[one], **ask)


# What the model really got wrong in the sample sets, kept as it was read. Also in docs/ACCURACY.md.
MISSES = {
    "long_orders": {"fourth-2": 1},  # a floor number read into the second address line
    "food_orders": {"harrow-5": 6, "harrow-7": 8},  # the unit "cases" read as "case", with the right unit code
}


@pytest.mark.parametrize("name", list(sample_sets()))
def test_labeled_set_on_recorded_readings(name, tmp_path):
    """Every labeled document through the real pipeline, on what the model really answered."""
    template, cases = sample_sets()[name]
    rep = run_eval(TEMPLATES / template / "config.yaml", cases, tmp_path, replay=cases.with_name("recordings.json"))
    misses = [(r["id"], c["name"]) for r in rep["results"] for c in r["extra"] + [c for d in r["documents"] for c in d["checks"]] if not c["ok"]]
    known = MISSES.get(name, {})
    assert Counter(case for case, _ in misses) == known and rep["cases_fully_correct"] == rep["cases"] - len(known)
    assert all(path.endswith((".uom", ".ship_to.line1")) for _, path in misses)


def test_demo(tmp_path):
    p = run_demo(tmp_path / "d", "invoice")
    n = p.jobs.total()
    assert n >= 5 and {j.status for j in p.jobs.list()} >= {"exported", "needs_review", "ignored"}
    assert run_demo(tmp_path / "d", "invoice").jobs.total() == n  # starting it again adds nothing


def test_topping_up_asks_only_for_new_documents(tmp_path, monkeypatch):
    """A set grows: kept answers are replayed, a mail without an attachment goes to the model, and both are kept."""
    from conftest import text_pdf

    (tmp_path / "a.pdf").write_bytes(text_pdf("a page with enough words on it to count as a text layer"))
    old = "as_of: 2026-12-22\ncases:\n- {id: one, file: a.pdf, sender: jake@summithw.com, expect: {status: exported, fields: {header.po_number: S-1}}}\n"
    (tmp_path / "cases.yaml").write_text(old)
    config = tmp_path / "t" / "config.yaml"
    shutil.copytree(TEMPLATES / "purchase_order", config.parent)
    config.write_text(config.read_text() + "\nemail_body_documents: true\n")
    kept, asked = tmp_path / "r.json", []
    first = Script().add("purchase_order", SUMMIT_PO, [BOLT])
    monkeypatch.setattr(llm_module, "build_llm", lambda cfg: FakeLLM(first))
    run_eval(config, tmp_path / "cases.yaml", tmp_path / "live", record=kept)
    before = json.loads(kept.read_text())

    second = Script().add("purchase_order", {**SUMMIT_PO, "po_number": "S-2"}, [BOLT])
    monkeypatch.setattr(llm_module, "build_llm", lambda cfg: FakeLLM(lambda *a: asked.append(1) or second(*a)))
    (tmp_path / "cases.yaml").write_text(old + "- {id: two, sender: jake@summithw.com, subject: Order S-2, body: 'Please send us 100 of the usual bolts, order S-2', expect: {fields: {header.po_number: S-2}}}\n")
    rep = run_eval(config, tmp_path / "cases.yaml", tmp_path / "more", record=kept, replay=kept)
    after = json.loads(kept.read_text())
    assert rep["accuracy"] == 1 and set(after) == {"one", "two"} and after["one"] == before["one"]
    assert len(asked) == len(after["two"])
