"""Full documents through the whole workflow: email or file in, matched and priced lines out.

    python eval/documents.py record    # needs a model: reads every document and keeps the answers
    python eval/documents.py replay    # no model: the same readings, today's code

Reports what was read right (each value against its label) and what became of each line.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from intakeflow.config import AgentsConfig
from intakeflow.llm import build_llm
from intakeflow.recordings import Recorder

from partsmatch import sample
from partsmatch.demo import FILES, cases, run

TWINS = sample.build().twins


def same(a: Any, b: Any) -> bool:
    if isinstance(b, (int, float)):
        return a is not None and abs(float(a) - float(b)) < 1e-6
    return " ".join(str(a or "").split()) == " ".join(str(b or "").split())


def check(case: dict[str, Any], jobs: list, show: bool = True) -> Counter:
    c: Counter = Counter()

    def bad(what: str) -> None:
        if show:
            print(f"   {case['id']}: {what}")

    if case["type"] == "ignored":
        c["documents right"] += all(j.status == "ignored" for j in jobs)
        return c
    if len(jobs) != 1 or jobs[0].document is None:
        bad(f"{len(jobs)} jobs, {[j.error for j in jobs]}")
        c["documents failed"] += 1
        return c
    j = jobs[0]
    doc = j.document
    plain = doc.to_plain()
    lines = plain["lines"]
    c["documents right"] += j.document_type == case["type"]
    head = plain["header"]
    for k, v in case["header"].items():
        got = doc.resolved.get("party_id") if k == "party" else head.get(k)
        c["values"] += 1
        c["values right"] += same(got, v)
        if not same(got, v):
            bad(f"{k}: read {got!r}, is {v!r}")
    if len(lines) != len(case["lines"]):
        bad(f"{len(lines)} lines read, {len(case['lines'])} on the page")
    for n, want in enumerate(case["lines"]):
        ln, r = (lines[n], doc.line_resolved[n]) if n < len(lines) else ({}, {})
        for k in ("text", "quantity", "their_part_number", "unit_price", "extension", "lead_time_days"):
            if k in want and not (k == "text" and not want[k]):
                got = ln.get("description" if k == "text" else k)
                c["values"] += 1
                c["values right"] += same(got, want[k])
                if not same(got, want[k]):
                    bad(f"line {n + 1} {k}: read {got!r}, is {want[k]!r}")
        if "new_cost" in want and r.get("new_cost") is not None:
            c["costs"] += 1
            c["costs right"] += abs(float(r["new_cost"]) - want["new_cost"]) < 1e-5
        number, how = r.get("item_number"), r.get("match")
        fine = {want["item"], *(k for k, v in TWINS.items() if v == want["item"])} if want["item"] else set()
        c["lines"] += 1
        kind = {"full": "", "left out": "incomplete line: ", "not kept": "item not kept: "}[want["kind"]]
        if how == "sure":
            normal = want["kind"] == "left out" and number in want["fits"]
            c[kind + ("matched, right" if number in fine or normal else "matched, WRONG")] += 1
            if not (number in fine or normal):
                bad(f"line {n + 1} WRONG: {want['text']!r} became {number}, is {want['item']}")
        elif how == "confirm":
            c[kind + ("proposed to a person, right" if number in fine or number in want.get("fits", ()) else "proposed to a person, not right")] += 1
        else:
            c[kind + ("said it is not in the records" if how == "none" else "question to the customer")] += 1
    missing = set(case["flags"]) - {f.code for f in j.flags}
    for f in missing:
        bad(f"no flag {f}: {sorted({x.code for x in j.flags})}")
    c["expected flags"] += len(case["flags"])
    c["expected flags raised"] += len(case["flags"]) - len(missing)
    return c


def report(done: dict[str, list], show: bool = True) -> Counter:
    total: Counter = Counter()
    for case in cases()["cases"]:
        if case["id"] in done:
            c = check(case, done[case["id"]], show)
            total += c
            if show:
                print(f"{case['title']}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    print("\nAll: " + ", ".join(f"{k} {v}" for k, v in total.items()))
    return total


def record() -> None:
    """One recorder per document, so that several are read at a time."""
    ids = [c["id"] for c in cases()["cases"]]
    answers: dict[str, Any] = {}
    lock = threading.Lock()

    def one(cid: str) -> tuple[str, list, float, Any]:
        llm = Recorder(build_llm(AgentsConfig(provider="claude_code")))
        t = time.time()
        with tempfile.TemporaryDirectory() as d:
            _, done = run(Path(d) / "t", llm, [cid])
        with lock:  # kept after every document, so that a fault later on loses nothing
            answers.update(llm.cases)
            (FILES / "recordings.json").write_text(json.dumps(answers, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{cid} read in {time.time() - t:.0f} s", flush=True)
        return cid, done[cid], time.time() - t, llm.usage

    with ThreadPoolExecutor(4) as pool:
        out = list(pool.map(one, ids))
    report({cid: jobs for cid, jobs, _, _ in out})
    for cid, _, s, usage in out:
        print(cid, f"{s:.0f} s", usage.as_dict(AgentsConfig().pricing))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("do", choices=["record", "replay"])
    if ap.parse_args().do == "record":
        return record()
    with tempfile.TemporaryDirectory() as d:
        t = time.time()
        _, done = run(Path(d) / "t")
        total = report(done)
        print(f"{time.time() - t:.0f} s")
    sys.exit(1 if any("WRONG" in k for k in total) else 0)


if __name__ == "__main__":
    main()
