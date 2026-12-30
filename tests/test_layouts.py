"""Grouping documents by their form, reading them with rules, and what a correction changes."""

import json
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from intakeflow import board, clusters, zones
from intakeflow.api import create_app
from intakeflow.demo import run_demo, sample_sets
from intakeflow.words import DocumentWords, Line, Word, _group

UI = Path(board.__file__).parent / "ui"
FORMS = {"HTF": "standard", "PC5": "paint", "LS-": "fixtures", "800": "home", "NL-": "broker", "M 4": "carbon"}  # how each sample form numbers its bills


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    return run_demo(tmp_path_factory.mktemp("board"), "bill_of_lading")


@pytest.fixture(scope="module")
def data(pipeline):
    return json.loads(json.dumps(board.collect(pipeline, pipeline.cfg.document_types[0]), default=str))


def readings(data, shared=()):
    lay = {x["id"]: x for x in data["state"]["layouts"]}
    return {d["id"]: zones.plain(zones.read(data["specs"], lay[d["layout"]]["rules"], list(shared), d["rows"])) for d in data["docs"]}


def score(data, shared=()):
    got = readings(data, shared)
    marks = [zones.compare(data["specs"], got[d["id"]], d["known"]) for d in data["docs"]]
    return sum(sum(m.values()) for m in marks), sum(len(m) for m in marks)


def doc(data, name, nth=0):
    return [d for d in data["docs"] if d["name"] == name][nth]


# ---------------------------------------------------------------- grouping


def test_every_form_is_one_group(data):
    groups = defaultdict(Counter)
    for d in data["docs"]:
        assert d["match"] == "known", d["name"]
        groups[d["layout"]][FORMS.get(d["name"][:3], "pad")] += 1
    assert len(data["docs"]) == 63 and len(groups) == 7
    assert all(len(c) == 1 for c in groups.values()), groups


def test_the_sender_plays_no_part(data, pipeline):
    """The same form with every party word replaced still lands in the same group."""
    dt = pipeline.cfg.document_types[0]
    forms = [clusters.Form(x["id"], x["first"], [(t, a, b) for t, a, b in x["labels"] if len(t) >= 3]) for x in data["state"]["layouts"]]
    jobs = {j.id: j for j in pipeline.jobs.list(limit=1000, document_type=dt.name)}
    for d in data["docs"][:20]:
        words = board._words(pipeline, jobs[d["id"]])
        party = clusters.party_words(d["known"]["header"])
        for ln in words.lines:
            for w in ln.words:
                if zones.norm(w.text) in party:
                    w.text = "Zyxco"
        assert clusters.match(forms, clusters.Page(d["id"], words)).form == d["layout"], d["name"]


def test_an_unseen_form_is_called_new(data, pipeline):
    jobs = {j.id: j for j in pipeline.jobs.list(limit=1000, document_type="bill_of_lading")}
    for left in data["state"]["layouts"]:
        forms = [clusters.Form(x["id"], x["first"], [(t, a, b) for t, a, b in x["labels"] if len(t) >= 3]) for x in data["state"]["layouts"] if x is not left]
        d = next(d for d in data["docs"] if d["layout"] == left["id"])
        m = clusters.match(forms, clusters.Page(d["id"], board._words(pipeline, jobs[d["id"]]), clusters.party_words(d["known"]["header"])))
        assert m.state == "new", (d["name"], m.score)


def page(words):
    return DocumentWords(_group([Word(t, x, y, x + 6 * len(t), y + 9) for t, x, y in words]))


FORM = [("INVOICE", 400, 40), ("Number", 400, 70), ("Customer", 40, 120), ("Article", 40, 220), ("Description", 120, 220), ("Quantity", 330, 220),
        ("Price", 420, 220), ("Amount", 500, 220), ("Total", 420, 500), ("Payment", 40, 560), ("Thank", 40, 600), ("Conditions", 200, 600)]


def test_a_turned_and_shifted_page_is_laid_over_the_form():
    form = clusters.Form("L1", "a", clusters.features(page(FORM)))
    moved = page([(t, 1.04 * x - 0.03 * y + 12, 0.03 * x + 1.04 * y - 9) for t, x, y in FORM])
    m = clusters.match([form], clusters.Page("b", moved))
    assert m.state == "known" and m.score == 1
    back = {w[0]: w for r in clusters.straighten(moved, m.fit) for w in r}
    assert all(abs(back[t][1] - x) < 1.5 and abs(zones.mid(back[t]) - y - 4.5) < 1.5 for t, x, y in FORM)


def test_two_forms_that_fit_equally_well_are_unclear():
    words = clusters.features(page(FORM))
    m = clusters.match([clusters.Form("L1", "a", words), clusters.Form("L2", "b", list(words))], clusters.Page("c", page(FORM)))
    assert m.state == "unclear"


def test_a_page_without_text_is_not_guessed():
    assert clusters.match([], clusters.Page("a", DocumentWords([]))).state == "unreadable"
    assert clusters.match([], clusters.Page("a", DocumentWords([Line([Word("X", 0, 0, 5, 9)], [(0, 1)])]))).state == "unreadable"


# ---------------------------------------------------------------- reading


def test_rules_from_one_document_read_the_rest(data):
    right, total = score(data)
    assert total == 2133
    assert right >= 1977  # 92.7 %, before anybody taught anything


def test_the_example_is_read_as_it_was_approved(data):
    lay = {x["id"]: x for x in data["state"]["layouts"]}
    got = readings(data)
    clean = [x["id"] for x in lay.values() if all(zones.compare(data["specs"], got[x["first"]], next(d for d in data["docs"] if d["id"] == x["first"])["known"]).values())]
    assert len(clean) >= 3


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_browser_reads_exactly_the_same(data, tmp_path):
    """zones.js and zones.py: every document, with rules of every kind added."""
    shared = [{"id": "a", "kind": "means", "field": "unit_type", "text": "SKD", "value": "skid"}, {"id": "b", "kind": "says", "field": "liftgate_delivery", "text": "liftgate", "value": True},
              {"id": "c", "kind": "blank", "field": "payment_terms", "text": "", "value": "prepaid"}]
    (tmp_path / "data.json").write_text(json.dumps({**data, "shared": shared}), encoding="utf-8")
    (tmp_path / "run.js").write_text(f"""const Z = require({json.dumps(str(UI / 'zones.js'))}), d = JSON.parse(require('fs').readFileSync(process.argv[2]));
      const lay = Object.fromEntries(d.state.layouts.map((l) => [l.id, l])), out = {{}};
      for (const x of d.docs) {{ const r = Z.plain(Z.read(d.specs, lay[x.layout].rules, d.shared, x.rows)); out[x.id] = [r, Z.compare(d.specs, r, x.known)]; }}
      console.log(JSON.stringify(out));""", encoding="utf-8")
    js = json.loads(subprocess.run(["node", str(tmp_path / "run.js"), str(tmp_path / "data.json")], capture_output=True, text=True, check=True).stdout)
    py = json.loads(json.dumps(readings(data, shared)))
    for d in data["docs"]:
        assert js[d["id"]][0] == py[d["id"]], d["name"]
        assert js[d["id"]][1] == zones.compare(data["specs"], py[d["id"]], d["known"]), d["name"]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_browser_makes_the_same_rule_from_the_same_words(data, tmp_path):
    lay = {x["id"]: x for x in data["state"]["layouts"]}
    cases = []
    for d in data["docs"]:
        one = lay[d["layout"]]
        for name, spec in data["specs"]["header"].items():
            v = d["known"]["header"].get(name)
            if spec["type"] == "boolean" or zones.empty(v):
                continue
            for words in zones.words_of(d["rows"], spec, v, one["labels"])[:2]:
                made = zones.rule_from(spec, d["rows"], words, v, one["labels"], {}, set(one["rules"]["fixed"]), [])
                cases.append({"doc": d["id"], "layout": one["id"], "field": name, "value": v, "words": words, "rule": made and made[0]})
    assert len(cases) > 400
    (tmp_path / "data.json").write_text(json.dumps({**data, "cases": cases}), encoding="utf-8")
    (tmp_path / "run.js").write_text(f"""const Z = require({json.dumps(str(UI / 'zones.js'))}), d = JSON.parse(require('fs').readFileSync(process.argv[2]));
      const lay = Object.fromEntries(d.state.layouts.map((l) => [l.id, l])), docs = Object.fromEntries(d.docs.map((x) => [x.id, x]));
      console.log(JSON.stringify(d.cases.map((c) => Z.ruleFrom(d.specs.header[c.field], docs[c.doc].rows, c.words, c.value, lay[c.layout].labels, {{}}, new Set(lay[c.layout].rules.fixed), []))));""", encoding="utf-8")
    js = json.loads(subprocess.run(["node", str(tmp_path / "run.js"), str(tmp_path / "data.json")], capture_output=True, text=True, check=True).stdout)

    def rounded(x):
        return {k: rounded(v) for k, v in x.items()} if isinstance(x, dict) else [rounded(v) for v in x] if isinstance(x, list) else round(x, 1) if isinstance(x, float) else x
    assert [c["field"] for c, r in zip(cases, js) if rounded(json.loads(json.dumps(c["rule"]))) != rounded(r)] == []


@pytest.mark.parametrize(("text", "want"), [
    ("12/14/2026", "2026-12-14"), ("12-08-26", "2026-12-08"), ("Dec 14, 2026", "2026-12-14"), ("14 December 2026", "2026-12-14"), ("2026-12-14", "2026-12-14"), ("13/45/2026", None), ("soon", None)])
def test_dates(text, want):
    assert zones.day(text, "mdy") == want


def test_numbers_and_addresses():
    assert zones.nums("5,480 lb and 92.5 and .40 and 1 ,305") == [5480, 92.5, 40, 1305]
    a = zones.address(["LINCOLN HOME CENTER", "3020 WABASH AVE", "SPRINGFIELD, IL62703", "48"])
    assert a and (a["name"], a["city"], a["state"], a["postal_code"]) == ("LINCOLN HOME CENTER", "SPRINGFIELD", "IL", "62703")
    assert zones.address(["415 Solvent Way, Des Moines, IA 50313"]) == {**dict.fromkeys(zones.ADDRESS), "line1": "415 Solvent Way", "city": "Des Moines", "state": "IA", "postal_code": "50313"}
    assert zones.address(["Call before delivery"]) is None


def test_a_label_glued_to_its_value_is_still_found():
    row = [["TOTAL", 40.0, 0.0, 70.0, 9.0], ["UNITS5", 74.0, 0.0, 110.0, 9.0]]
    assert zones.label_at(row, "TOTALUNITS") == [(0, 1, "5")]


# ---------------------------------------------------------------- what a correction changes


def test_the_closer_rule_wins_and_a_phrase_settles_a_field(data):
    d = doc(data, "HTF-0088226")
    lay = json.loads(json.dumps(next(x for x in data["state"]["layouts"] if x["id"] == d["layout"])))
    everywhere = [{"id": "s", "kind": "means", "field": "unit_type", "text": "SKD", "value": "crate"}, {"id": "p", "kind": "says", "field": "liftgate_delivery", "text": "liftgate required", "value": True}]
    got = zones.read(data["specs"], lay["rules"], everywhere, d["rows"])
    assert got["lines"][1]["unit_type"]["value"] == "crate"
    assert got["header"]["liftgate_delivery"]["value"] is True and got["header"]["liftgate_delivery"]["by"] == "all"
    lay["rules"]["taught"].append({"id": "o", "kind": "means", "field": "unit_type", "text": "SKD", "value": "skid"})
    assert zones.read(data["specs"], lay["rules"], everywhere, d["rows"])["lines"][1]["unit_type"]["value"] == "skid"


def test_an_empty_place_is_filled_only_when_nothing_was_printed(data):
    d = doc(data, "HTF-0088226")
    lay = next(x for x in data["state"]["layouts"] if x["id"] == d["layout"])
    rule = [{"id": "b", "kind": "blank", "field": "unit_type", "text": "", "value": "pallet"}]
    line = zones.read(data["specs"], lay["rules"], rule, d["rows"])["lines"][1]["unit_type"]
    assert line["value"] is None and "SKD" in line["problem"]  # something is printed: it is not read, not guessed


def test_one_rule_for_all_layouts_helps_every_group_and_harms_none(data):
    before, total = score(data)
    after, _ = score(data, [{"id": "s", "kind": "means", "field": "unit_type", "text": "DRM", "value": "drum"}, {"id": "t", "kind": "means", "field": "unit_type", "text": "SKD", "value": "skid"}])
    assert after == before + 4, total  # four documents in two groups write DRM or SKD


# ---------------------------------------------------------------- keeping it


@pytest.fixture
def client(pipeline):
    pipeline.jobs.set_meta("layouts:bill_of_lading", board.State().model_dump_json())
    with TestClient(create_app(pipeline, start_workers=False), base_url="http://localhost", headers={"X-Requested-With": "intakeflow"}) as c:
        yield c


def test_the_board_over_the_api(client):
    got = client.get("/api/layouts").json()
    assert got["can_edit"] and len(got["docs"]) == 63 and got["state"]["version"] == 1
    state = got["state"]
    state["shared"].append({"id": "x", "kind": "means", "field": "unit_type", "text": "SKD", "value": "skid", "at": "2026-12-30"})
    state["history"].append({"what": "SKD means skid", "before": 1, "after": 2, "by": "somebody else"})
    saved = client.put("/api/layouts/bill_of_lading", json=state)
    assert saved.status_code == 200 and saved.json()["state"]["version"] == 2
    assert saved.json()["state"]["history"][0]["by"] != "somebody else"
    assert client.put("/api/layouts/bill_of_lading", json=state).status_code == 409  # an older copy never overwrites a newer one
    again = client.get("/api/layouts?type=bill_of_lading").json()["state"]
    assert again["shared"][0]["text"] == "SKD" and [x["id"] for x in again["layouts"]] == [x["id"] for x in state["layouts"]]


def test_a_person_can_place_a_document(client):
    got = client.get("/api/layouts").json()
    d, other = got["docs"][0], next(x["id"] for x in got["state"]["layouts"] if x["id"] != got["docs"][0]["layout"])
    got["state"]["placed"][d["id"]] = other
    assert client.put("/api/layouts/bill_of_lading", json=got["state"]).status_code == 200
    assert next(x for x in client.get("/api/layouts").json()["docs"] if x["id"] == d["id"])["layout"] == other


@pytest.mark.parametrize("break_it", [
    lambda s: s["shared"].append({"id": "x", "kind": "means", "field": "nonsense", "text": "a", "value": "b"}),
    lambda s: s["layouts"][0]["rules"]["header"].update(bol_number={"how": ["text"]}),
    lambda s: s["layouts"][0]["rules"]["taught"].append({"kind": "run", "field": "bol_number"}),
])
def test_rules_the_reader_could_not_follow_are_refused(client, break_it):
    state = client.get("/api/layouts").json()["state"]
    break_it(state)
    assert client.put("/api/layouts/bill_of_lading", json=state).status_code in (400, 422)
    assert client.get("/api/layouts").json()["state"]["version"] == 1


def test_pages_and_unknown_names(client):
    d = client.get("/api/layouts").json()["docs"][0]
    assert client.get(f"/api/layouts/pages/{d['id']}.png").content[:4] == b"\x89PNG"
    assert client.get("/api/layouts/pages/none.png").status_code == 404
    assert client.get("/api/layouts?type=none").status_code == 404
    assert "zones.js" in client.get("/layouts").text and client.get("/ui/layouts.js").status_code == 200


def test_the_words_beside_the_recordings_cover_every_scan(pipeline):
    cases = sample_sets()["bill_of_lading"][1]
    recorded = json.loads(cases.with_name("words.json").read_text(encoding="utf-8"))
    assert yaml.safe_load(cases.read_text(encoding="utf-8"))["cases"]
    for j in pipeline.jobs.list(limit=1000):
        if j.document:
            assert board.words_name(j) in recorded[j.sha256], j.attachment_name


def test_a_board_without_text_in_its_scans_still_opens(tmp_path, monkeypatch):
    """The smallest server has no OCR engine: such pages are shown in no group, never put in a wrong one."""
    p = run_demo(tmp_path, "bill_of_lading")
    monkeypatch.setattr(board, "_words", lambda *_: DocumentWords([], "none"))
    got = board.collect(p, p.cfg.document_types[0])
    assert got["state"]["layouts"] == [] and all(d["match"] == "unreadable" and d["layout"] is None for d in got["docs"])
