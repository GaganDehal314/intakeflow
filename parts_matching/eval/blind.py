"""Blind test of the matcher: request lines written by a model that has never seen the matcher or its word lists.

    python eval/blind.py write            # needs a model: writes the sets that are not in eval/blind yet
    python eval/blind.py score tuning     # no model: what the matcher does with them
    python eval/blind.py score heldout --show 30

The writer gets a plain description of a part (`Item.plain`) and the kind of person to imitate. It is never told how
the records are worded. Three kinds of line:

    full       everything needed is there: the right item, or at least a question that offers it
    left out   one characteristic is missing on purpose: the matcher has to ask, not guess
    not kept   the company does not stock it: the matcher has to say so

The tuning set may be looked at to improve the family files. The held-out set was scored once and only then studied, so
from that moment it was no longer blind. The fresh set was written after the last change learned from it.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from intakeflow.config import AgentModel, AgentsConfig
from intakeflow.llm import ClaudeCodeLLM, build_llm, strict_object, text_block

from partsmatch import sample
from partsmatch.catalog import Catalog
from partsmatch.decide import Matcher, Request
from partsmatch.families import load_rulebook

HERE = Path(__file__).parent / "blind"
SETS = {"tuning": (1, 250), "heldout": (2, 600), "fresh": (3, 400)}
PER_CALL = 25
WRITERS = ["claude-opus-5-6", "claude-sonnet-5-6"]
PEOPLE = [
    "a purchasing clerk who retypes what the maintenance crew scribbled, abbreviating heavily and inconsistently",
    "a mechanic who emails from a phone: lower case, slang, few symbols, sizes the way people say them",
    "an ERP system that prints item texts in capitals with a 40 character limit, noun first, commas or none",
    "a careful engineer who writes full words, standards and units",
    "a buyer at a plant in Mexico or Quebec who writes English with decimal sizes now and then",
    "an old hand at a machine shop who uses trade shorthand only insiders know",
    "an office manager who does not know parts and describes them in everyday words, but copies every number",
    "a buyer who pastes lines from another distributor's catalog, with its own word order and punctuation",
]
SYSTEM = """You write realistic request lines for industrial parts, as they appear in emails, spreadsheets and purchase requisitions sent to a distributor.
For each part you get its facts. Write one line for it the way the given person would. Vary the wording, order, abbreviations and punctuation from line to line; real people are not consistent.
- Every fact listed has to be recoverable by somebody who knows the trade, unless it is listed under "leave out". Usual trade shorthand counts, and so does leaving out what the trade takes for granted, such as the thread count of an ordinary coarse thread.
- Say nothing at all about what is listed under "leave out", and do not hint that it is missing.
- Do not add facts, part numbers, brands or quantities that are not given. Do not contradict a fact.
- Do not explain. The line only, no quotes around it."""
SCHEMA = strict_object({"lines": {"type": "array", "items": strict_object({"id": {"type": "integer"}, "text": {"type": "string"}})}})

# What a distributor like the made-up one does not stock: (group, what to look for in the description, what to write instead).
NOT_KEPT = [
    ("bolt", "grade 5, zinc plated", "grade 2, zinc plated"), ("bolt", "grade 8, yellow zinc plated", "grade 8, plain finish"), ("bolt", "18-8 stainless steel", "silicon bronze"), ("bolt", ", 2 inch long", ", 2-3/8 inch long"), ("bolt", ", 40 mm long", ", 45 mm long"),
    ("nut", "18-8 stainless steel", "brass"), ("nut", "grade 5, zinc plated", "grade 2, zinc plated"), ("washer", "18-8 stainless steel", "brass"), ("washer", "316 stainless steel", "nylon"), ("socket screw", "18-8 stainless steel", "titanium"),
    ("rod", "3 feet long", "2 feet long"), ("bearing", "made by NSK", "made by Timken"), ("bearing", "C3 clearance", "C4 clearance"), ("pipe fitting", "class 150 malleable iron", "class 300 malleable iron"), ("pipe fitting", "class 3000 forged steel", "class 6000 forged steel"),
    ("pipe fitting", "schedule 40", "schedule 80"), ("seal", "nitrile (Buna-N), 70 durometer", "nitrile (Buna-N), 90 durometer"), ("seal", "EPDM, 70 durometer", "silicone, 70 durometer"), ("chain", "20 teeth", "21 teeth"), ("valve", "threaded", "solder ends"),
]


def name(i: sample.Item) -> str:
    """What kind of thing it is, without its size: items with the same name differ only in their characteristics."""
    return re.sub(r"[\d/.-]+|\b(sealed|M)\b", "#", i.plain.split(",")[0])


def cases(company: sample.Company, seed: int, count: int) -> list[dict]:
    rnd = random.Random(seed * 7919)
    items = [i for i in company.items if i.number not in company.twins]
    groups: dict[str, list[sample.Item]] = defaultdict(list)
    for i in items:
        groups[i.group].append(i)
    alike: dict[tuple, list[sample.Item]] = defaultdict(list)
    for i in company.items:
        alike[i.group, name(i)].append(i)
    weight = {g: len(v) ** 0.5 for g, v in groups.items()}  # small groups are seen too
    out: list[dict] = []
    while len(out) < count:
        it = rnd.choice(groups[rnd.choices(list(weight), list(weight.values()))[0]])
        kind = rnd.choices(("full", "left out", "not kept"), (70, 18, 12))[0]
        case = {"kind": kind, "item": it.number, "facts": it.plain}
        if kind == "left out":
            known = [k for k in it.parts if it.parts[k]]
            missing = rnd.choice(known)
            fits = [o.number for o in alike[it.group, name(it)] if all(o.parts.get(k) == v for k, v in it.parts.items() if k != missing)]
            if missing in ("number", "variant", "kind", "type") or len({o.parts.get(missing) for o in company.items if o.number in fits}) < 2:
                continue
            case |= {"leave_out": missing, "fits": fits}
        elif kind == "not kept":
            found = [(a, b) for g, a, b in NOT_KEPT if g == it.group and a in it.plain]
            if not found:
                continue
            a, b = rnd.choice(found)
            case |= {"item": "", "facts": it.plain.replace(a, b), "near": it.number}
            if any(o.plain == case["facts"] for o in company.items):
                continue
        out.append(case)
    for n, c in enumerate(out):
        c["person"] = (n // PER_CALL) % len(PEOPLE)
        c["writer"] = WRITERS[(n // PER_CALL) % len(WRITERS)]
    return out


def write() -> None:
    company = sample.build()
    llm = build_llm(AgentsConfig(provider="claude_code"))
    assert isinstance(llm, ClaudeCodeLLM)
    HERE.mkdir(exist_ok=True)
    jobs = []
    sets = {s: cases(company, *SETS[s]) for s in SETS if not (HERE / f"{s}.json").exists()}
    for s, rows in sets.items():
        jobs += [(s, k, rows[k:k + PER_CALL]) for k in range(0, len(rows), PER_CALL)]

    def ask(job: tuple[str, int, list[dict]]) -> None:
        s, k, rows = job
        parts = [{"id": k + n, "facts": c["facts"], **({"leave out": f"{c['leave_out']} ({sample_value(company, c)})"} if "leave_out" in c else {})} for n, c in enumerate(rows)]
        text = f"PERSON: {PEOPLE[rows[0]['person']]}\n\nPARTS\n" + "\n".join(json.dumps(p, ensure_ascii=False) for p in parts)
        for attempt in range(3):
            got = {x["id"]: x["text"] for x in llm.structured(task="blind", agent=AgentModel(model=rows[0]["writer"], effort="low"), system=SYSTEM, content=[text_block(text)], schema=SCHEMA)["lines"]}
            if all(p["id"] in got for p in parts):
                break
            print(s, k, "incomplete, asking again", attempt)
        for n, c in enumerate(rows):
            c["text"] = got[k + n].strip()
        print(s, k, "written", flush=True)

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(ask, jobs))
    for s, rows in sets.items():
        (HERE / f"{s}.json").write_text("[\n" + ",\n".join(json.dumps(c, ensure_ascii=False) for c in rows) + "\n]\n", encoding="utf-8")


def sample_value(company: sample.Company, c: dict) -> str:
    return next(i.parts[c["leave_out"]] for i in company.items if i.number == c["item"])


def matcher(company: sample.Company) -> Matcher:
    return Matcher(Catalog.build(company.tables["items"], load_rulebook()), {})


def judge(c: dict, d, twins: dict[str, str]) -> str:
    """One word for what happened. Only `sure` goes through without a person."""
    same = {c["item"], *(k for k, v in twins.items() if v == c["item"])}
    offered = {i.number for i in d.options} | ({d.item.number} if d.item else set())
    if d.status == "sure":
        if c["kind"] == "full":
            return "right" if d.item.number in same else "WRONG"
        if c.get("leave_out") == "clearance" and d.item.part.facts.get("clearance") == "normal" and d.item.number in c["fits"]:
            return "normal, as the standard says"  # ISO: a bearing number without a clearance means normal clearance
        return "WRONG" if c["kind"] == "not kept" or d.item.number not in c["fits"] else "GUESSED"
    if c["kind"] == "not kept":
        return "said it is not kept" if d.status == "none" else "asked"
    return "asked, item offered" if offered & same else "asked, item not offered"


def score(which: str, show: int, only: str = "") -> Counter:
    company = sample.build()
    m = matcher(company)
    rows = json.loads((HERE / f"{which}.json").read_text(encoding="utf-8"))
    tally: dict[str, Counter] = defaultdict(Counter)
    by_group: dict[str, Counter] = defaultdict(Counter)
    items = {i.number: i for i in company.items}
    shown = 0
    for c in rows:
        d = m.decide(Request(c["text"]))
        w = judge(c, d, company.twins)
        tally[c["kind"]][w] += 1
        by_group[items[c["item"] or c["near"]].group][("full " if c["kind"] == "full" else "") + w] += 1
        if shown < show and w not in ("right", "said it is not kept") and (not only or only in w) and not (c["kind"] == "left out" and w == "asked, item offered"):
            shown += 1
            print(f"{w:24} {c['text']}\n    facts: {c['facts']}{'  LEFT OUT ' + c['leave_out'] if 'leave_out' in c else ''}\n    {d.status}: {d.item.description if d.item else ''} {d.reason[:140]}\n    read: {d.part.family} {d.part.facts} UNREAD {d.part.unread}\n    record: {items[c['item'] or c['near']].description}")
    for k, t in tally.items():
        n = sum(t.values())
        print(f"{k} ({n}): " + ", ".join(f"{w} {v} ({v / n:.0%})" for w, v in t.most_common()))
    for g, t in sorted(by_group.items()):
        full = sum(v for w, v in t.items() if w.startswith("full"))
        print(f"   {g:14} matched by itself {t['full right']}/{full}")
    return sum(tally.values(), Counter())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="do", required=True)
    sub.add_parser("write")
    s = sub.add_parser("score")
    s.add_argument("set", choices=list(SETS))
    s.add_argument("--show", type=int, default=0)
    s.add_argument("--only", default="")
    a = ap.parse_args()
    if a.do == "write":
        write()
    elif score(a.set, a.show, a.only)["WRONG"]:
        raise SystemExit("a line went to the wrong item")
