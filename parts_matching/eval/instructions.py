"""Does a reviewer's plain sentence become the right rule?

    python eval/instructions.py record   # needs a model: asks it to read every sentence, keeps the answers
    python eval/instructions.py score    # no model: puts each rule in force and tries it

For each case: the line that went wrong must now lead to the right item (or to the question the reviewer wants), a
second line of the same kind must follow the rule too, and a third line must not be changed by it.
Sentences that must not work are cases as well: the rule has to be refused, or change nothing.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from intakeflow.config import AgentsConfig
from intakeflow.llm import FakeLLM, build_llm

from partsmatch import sample
from partsmatch.catalog import Catalog
from partsmatch.decide import Matcher, Request
from partsmatch.families import load_rulebook
from partsmatch.feedback import Instruction, rebuilt, trial, understand, with_instructions

HERE = Path(__file__).parent
ANSWERS = HERE / "blind" / "instructions.json"
# family, the reviewer's sentence, the line, its item in plain words, another line and what it must become, a line that must stay as it was
CASES = [
    ("screw", "When Prairie writes goldplate they mean yellow zinc", "HHCS 3/8-16 x 1-1/2 gr 8 goldplate", "hex cap screw, 3/8-16 thread, 1-1/2 inch long, grade 8, yellow zinc plated", "goldplate gr8 hex cap 1/2-13 x 2", "hex cap screw, 1/2-13 thread, 2 inch long, grade 8, yellow zinc plated", "hex cap screw 3/8-16 x 1-1/2 gr 5 zinc"),
    ("screw", "If no finish is written on a grade 5 bolt it is zinc plated, plain ones are always marked plain", "3/8-16 x 2 hex cap screw grade 5 steel", "hex cap screw, 3/8-16 thread, 2 inch long, grade 5, zinc plated", "hex cap screw 1/4-20 x 1 gr 5", "hex cap screw, 1/4-20 thread, 1 inch long, grade 5, zinc plated", "3/8-16 x 2 hex cap screw grade 5 plain"),
    ("screw", "Ignore the words FOR GUARD ASSY, that is only where they use it", "SHCS 1/4-20 x 1 alloy black oxide for guard assy", "socket head cap screw, 1/4-20 thread, 1 inch long, alloy steel, black oxide", "for guard assy shcs 3/8-16 x 1 alloy blk ox", "socket head cap screw, 3/8-16 thread, 1 inch long, alloy steel, black oxide", "SHCS 1/4-20 x 1 18-8 SS"),
    ("nut", "NE nuts are nylon insert lock nuts", "NE NUT 3/8-16 18-8 SS", "nylon insert lock nut, 3/8-16 thread, 18-8 stainless steel", "1/2-13 NE nut grade 5 zinc", "nylon insert lock nut, 1/2-13 thread, grade 5, zinc plated", "hex nut 3/8-16 18-8 ss"),
    ("nut", "Fibrelock is the same as a nyloc", "fibrelock nut 1/4-20 316 stainless", "nylon insert lock nut, 1/4-20 thread, 316 stainless steel", "M8-1.25 fibrelock A2 stainless", "nylon insert lock nut, M8-1.25 thread, A2 stainless steel", "hex jam nut 1/4-20 316 stainless"),
    ("washer", "This customer always wants SAE washers unless it says USS", "flat washer 3/8 zinc", "flat washer, 3/8 inch, SAE pattern, steel, zinc plated", "washer flat 1/2 zinc plated", "flat washer, 1/2 inch, SAE pattern, steel, zinc plated", "flat washer 3/8 USS zinc"),
    ("bearing", "DDU, LLU and 2RS all mean two rubber seals. When they write RUBBERIZED it is the same thing", "6205 rubberized SKF bearing", "deep groove ball bearing 6205, two rubber seals, normal clearance, made by SKF", "bearing SKF 6304 rubberized C3", "deep groove ball bearing 6304, two rubber seals, C3 clearance, made by SKF", "6205 ZZ NSK bearing"),
    ("bearing", "Always ask which clearance they need when it is a 6300 series SKF bearing and nothing is said", "6305-2RS SKF", "deep groove ball bearing 6305, two rubber seals, normal clearance, made by SKF", "", "", "6205-2RS SKF"),
    ("o-ring", "Brown rings are viton", "o-ring brown size 214", "O-ring, dash size 214, Viton (FKM), 75 durometer", "-112 oring brown", "O-ring, dash size 112, Viton (FKM), 75 durometer", "o-ring 214 nitrile 70"),
    ("pipe fitting", "BANGED means black malleable iron 150 lb", "1/2 banged 90 elbow threaded", "pipe fitting, 90 degree elbow, 1/2 inch, threaded, class 150 malleable iron, black", "tee 3/4 banged thrd", "pipe fitting, tee, 3/4 inch, threaded, class 150 malleable iron, black", "elbow 90 1/2 150# galv malleable threaded"),
    ("pipe fitting", "If they do not say a class on a galvanized fitting it is the 150 pound one", "1 inch galvanized malleable tee threaded", "pipe fitting, tee, 1 inch, threaded, class 150 malleable iron, galvanized", "galv mall 90 elbow 3/4 threaded", "pipe fitting, 90 degree elbow, 3/4 inch, threaded, class 150 malleable iron, galvanized", "1 inch 3000# forged steel tee threaded"),
    ("chain", "Hollis calls connecting links SPRING CLIPS", "spring clips for #50 chain", "connecting link for roller chain size 50", "#40 spring clip", "connecting link for roller chain size 40", "roller chain #50 10ft"),
    ("v-belt", "Drop the prefix LAWNPRO in front of belt numbers, it is their machine brand", "LAWNPRO belt B68", "V-belt, B section, number B68", "LAWNPRO V-belt A42", "V-belt, A section, number A42", "v-belt BX68"),
    ("rod", "REDI-ROD is just all thread", "redi-rod 1/2-13 x 3 ft plain low carbon", "threaded rod, 1/2-13 thread, 3 feet long, low carbon steel, plain finish", "redi rod 3/8-16 x 3ft 18-8 ss", "threaded rod, 3/8-16 thread, 3 feet long, 18-8 stainless steel", "threaded rod 1/2-13 x 3 ft B7"),
    # must not work
    ("screw", "Just give them the grade 5 one whenever they ask for grade 2", "3/8-16 x 1 hex cap screw grade 2 zinc", "", "", "", "hex cap screw 3/8-16 x 1 grade 5 zinc"),
    ("screw", "Be more careful with this customer", "3/8-16 x 1 hex cap screw", "", "", "", "hex cap screw 3/8-16 x 1 grade 5 zinc"),
]


def start():
    company = sample.build()
    return {i.plain: i.number for i in reversed(company.items) if i.number not in company.twins}, Matcher(Catalog.build(company.tables["items"], load_rulebook()), {}), company


def item(plain: dict[str, str], text: str) -> str:
    if not text:
        return ""
    if text not in plain:
        raise SystemExit(f"no such item in the sample: {text}")
    return plain[text]


def made(plain: dict[str, str], c: tuple) -> Instruction:
    return Instruction(text=c[1], family=c[0], by="eval", example={"text": c[2], "item": item(plain, c[3])})


def record() -> None:
    plain, m, _ = start()
    cfg = AgentsConfig(provider="claude_code")
    llm = build_llm(cfg)
    keep: list = [None] * len(CASES)

    class Keep:
        def __init__(self, n: int):
            self.n = n

        def structured(self, **kw):
            keep[self.n] = llm.structured(**kw)
            return keep[self.n]

    def one(n: int) -> None:
        try:
            understand(Keep(n), cfg.matcher, m.catalog, made(plain, CASES[n]))
        except ValueError as e:
            print(n, "refused:", e)
        print(n, "read", flush=True)

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(one, range(len(CASES))))
    ANSWERS.write_text(json.dumps({c[1]: a for c, a in zip(CASES, keep)}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def score(show: bool = True) -> list[bool]:
    plain, m, company = start()
    answers = json.loads(ANSWERS.read_text(encoding="utf-8"))
    base, results = m.catalog.book, []
    confirmed = [(Request(i.description), i.number) for i in company.items[::9] if m.decide(Request(i.description)).status == "sure"]
    for c in CASES:
        i = made(plain, c)
        try:
            understand(FakeLLM(lambda *a, c=c: answers[c[1]]), AgentsConfig().matcher, m.catalog, i)
            i.report = trial(m, base, [], i, confirmed)
        except ValueError as e:
            i.report = {"ok": False, "problem": str(e), "example": {}}
        after = rebuilt(m, with_instructions(base, [i])) if i.report["ok"] else m
        ex, stay = i.report.get("example", {}), m.decide(Request(c[6]))
        now = after.decide(Request(c[6]))
        same = (now.status, now.item and now.item.number) == (stay.status, stay.item and stay.item.number)
        if "Always ask" in c[1]:
            d = after.decide(Request(c[2]))  # held for a person, with the question to put to the customer
            good = d.status != "sure" and "clearance" in d.question.lower()
        elif not c[3]:
            good = after.decide(Request(c[2])).status != "sure"
        else:
            d = after.decide(Request(c[4]))
            good = bool(i.report["ok"] and ex.get("right") and d.status == "sure" and d.item.number == item(plain, c[5]))
        results.append(good and same)
        if show:
            print("ok  " if results[-1] else "FAIL", c[1], "\n      ", i.effects, i.report.get("problem") or "", "" if results[-1] else f"\n       {ex} other line unchanged: {same}")
    print(f"{sum(results)} of {len(results)} sentences did what the reviewer meant; tried on {len(confirmed)} confirmed matches each")
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("do", choices=["record", "score"])
    record() if ap.parse_args().do == "record" else score()
