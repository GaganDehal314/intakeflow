"""Templates, second readers and the comparison table. `python eval/cost/bench.py score` replays the kept answers."""

from __future__ import annotations

import json
import pickle
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import bench as B
import marks as M

from intakeflow import layouts as ly
from intakeflow.agents import reader as rd
from intakeflow.models import ExtractedDocument, FieldValue
from intakeflow.words import DocumentWords, document_words

ROOT = Path(__file__).parent
# USD per million tokens: input, output (25 Dec 2026, platform.claude.com/docs/en/about-claude/pricing). Prompts here stay under Haiku's 100K step.
PRICE = {B.OPUS: (4.0, 20.0), B.SONNET: (2.0, 10.0), B.HAIKU: (0.10, 0.50)}


def cost(model: str, usage: list[int]) -> float:
    """As one uncached API call. Claude Code writes the prompt to its cache; the API call of the product would not."""
    return ((usage[0] + usage[2] + usage[3]) * PRICE[model][0] + usage[1] * PRICE[model][1]) / 1e6


def answers(stage: str) -> dict[str, dict]:
    p = ROOT / f"answers/{stage}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _words(path: str) -> DocumentWords:
    return document_words(Path(path).read_bytes())


def all_words(docs: dict[str, dict]) -> dict[str, DocumentWords]:
    cache = ROOT / "requests/words.pkl"
    have = pickle.loads(cache.read_bytes()) if cache.exists() else {}  # noqa: S301 - written by this script
    todo = [k for k in docs if k not in have]
    if todo:
        with ProcessPoolExecutor() as ex:
            have |= dict(zip(todo, ex.map(_words, [str(ROOT / docs[k]["file"]) for k in todo], chunksize=4)))
        cache.parent.mkdir(exist_ok=True)
        cache.write_bytes(pickle.dumps(have))
    return {k: have[k] for k in docs}


def marked(docs: dict[str, dict]) -> tuple[dict[str, dict], dict[str, DocumentWords]]:
    """The documents with the marks to score against."""
    words, fixes = all_words(docs), json.loads((ROOT / "corrections.json").read_text())
    for k, d in docs.items():
        M.printed_numbers(d, words[k])
    return {k: M.correct(d, fixes.get(k)) for k, d in docs.items()}, words


def full_reading(dt: Any, answer: dict) -> ExtractedDocument:
    """What the product's extractor makes of an answer."""
    doc = ExtractedDocument(document_type=dt.name, notes=answer.get("document_notes", ""))
    doc.header = {f.name: FieldValue(**(answer["header"].get(f.name) or {})) for f in dt.header_fields}
    doc.lines = [{f.name: FieldValue(**(row.get(f.name) or {})) for f in dt.line_item_fields} for row in answer.get("line_items") or []]
    doc.line_resolved = [{} for _ in doc.lines]
    return doc


def templates(docs: dict[str, dict], words: dict[str, DocumentWords]) -> tuple[dict[str, dict], dict[str, list[ly.Sample]]]:
    """One template per form, learned from what Opus read on its first three documents. No human label is used."""
    dt, full = B.types()["broadcast_order"], answers("full")
    samples: dict[str, list[ly.Sample]] = defaultdict(list)
    for k, d in docs.items():
        if d["part"] == "learn":
            samples[d["form"]].append(ly.Sample(words[k], full_reading(dt, full[f"full.opus/{k}"]["answer"]), k))
    return {form: ly.learn(dt, s) for form, s in samples.items()}, samples


def short_requests() -> list[dict]:
    dt, docs = B.types()["broadcast_order"], B.documents("learn", "test", "tune")
    words = all_words(docs)
    bodies, _ = templates(docs, words)
    out = []
    system, schema = rd.short_system(B.tenant().tenant, dt), rd.short_schema(dt)
    for k, d in docs.items():
        if d["part"] == "learn":
            continue
        hint = ly.hints(bodies.get(d["form"]))
        for arm, template, models in (("short", hint, ["haiku"] if d["part"] == "tune" else ["opus", "sonnet", "haiku"]), ("plain", "", ["haiku"])):
            if arm == "plain" and (d["part"] == "tune" or not hint):
                continue  # a document without a known form has no template to leave out
            req = {"task": "read", "effort": "low", "system": system, "schema": schema, "content": rd.short_content(dt, B.pdf_of(d), words[k], B.message(k), template)}
            out += [{"id": f"{arm}.{m}/{k}", "model": B.MODELS[m], **req} for m in models]
    return out


def known_forms(samples: dict[str, list[ly.Sample]]) -> rd.Known:
    """What the product would know after reading the same 30 documents."""
    return rd.build(B.types()["broadcast_order"], [s for ss in samples.values() for s in ss])


def fresh_requests() -> list[dict]:
    dt, docs = B.types()["broadcast_order"], B.documents("learn", "fresh")
    words = all_words(docs)
    known = known_forms(templates(docs, words)[1])
    system, schema = rd.short_system(B.tenant().tenant, dt), rd.short_schema(dt)
    out = []
    for k, d in docs.items():
        if d["part"] == "fresh":
            form = rd.recognize(known, words[k])
            content = rd.short_content(dt, B.pdf_of(d), words[k], B.message(k), ly.hints(form.body if form else None))
            out += [{"id": f"short.{m}/{k}", "model": B.MODELS[m], "task": "read", "effort": "low", "system": system, "schema": schema, "content": content} for m in ("haiku", "sonnet")]
    return out


IMPORTANT = {"header.gross_amount", "header.flight_start", "header.flight_end", "line.amount", "line.channel"}


@dataclass
class Bench:
    """Everything a setup needs to be replayed."""

    dt: Any
    docs: dict[str, dict]
    words: dict[str, DocumentWords]
    known: rd.Known
    full: dict[str, dict]
    short: dict[str, dict]
    pages: dict[str, Any]
    seen: dict[tuple, tuple] = field(default_factory=dict)

    @classmethod
    def load(cls) -> Bench:
        dt, docs = B.types()["broadcast_order"], B.documents("learn", "test", "tune", *(["fresh"] if answers("fresh") else []))
        docs, words = marked(docs)
        fresh = answers("fresh")
        return cls(dt, docs, words, known_forms(templates(docs, words)[1]), answers("full") | fresh, answers("short") | fresh, {k: rd._Finder(w) for k, w in words.items()})

    def of(self, part: str) -> list[str]:
        return [k for k, d in self.docs.items() if d["part"] == part]

    def answer(self, arm: str, k: str) -> tuple[dict, float]:
        a = (self.full if arm.startswith(("full", "sort")) else self.short)[f"{arm}/{k}"]
        return a["answer"], cost(B.MODELS[arm.split(".")[1]], a["usage"])

    def read(self, arm: str, k: str, checked: bool = False) -> tuple[ExtractedDocument, float, list[str]]:
        """One reading, its cost and, if checked by code, the reasons to doubt it."""
        if (arm, k, checked) not in self.seen:
            self.seen[arm, k, checked] = self._read(arm, k, checked)
        return self.seen[arm, k, checked]

    def _read(self, arm: str, k: str, checked: bool) -> tuple[ExtractedDocument, float, list[str]]:
        answer, usd = self.answer(arm, k)
        if arm.startswith("full"):
            return full_reading(self.dt, answer), usd, []
        doc = rd.to_document(self.dt, answer, self.words[k] if checked or arm == "short.sonnet" else None)
        why = []
        if checked:
            form = rd.recognize(self.known, self.words[k])
            second = self.known.tagger.read(self.dt, self.words[k]) if form and self.words[k].source != "none" else None
            new = rd.notices(self.words[k], form.samples if form else [])
            if new:  # the product goes straight to the full reading
                return doc, usd, [FULL, *new]
            why = rd.doubts(self.dt, doc, self.words[k], answer, form.body if form else None, IMPORTANT, second) + self.gaps(k, doc)
        return doc, usd, why

    def gaps(self, k: str, doc: ExtractedDocument) -> list[str]:
        form = rd.recognize(self.known, self.words[k])
        return rd.left_out(self.dt, doc, self.words[k], form.samples if form else [])

    def marks(self, k: str, doc: ExtractedDocument) -> M.Marks:
        return M.compare(self.dt, self.docs[k], doc, self.pages[k])

    def cascade(self, k: str, steps: tuple[str, ...]) -> tuple[ExtractedDocument, float, str]:
        """The first reading has to be confirmed by code, a middle one by agreeing with the reading before it; the last one stands.
        Returns the document, the cost of all steps taken and the step that settled it."""
        usd, before = 0.0, None
        for arm in steps:
            doc, price, why = self.read(arm, k, checked=len(steps) > 1 and arm == steps[0])
            usd += price
            if before is not None and not rd.unsettled(self.dt, before, doc, self.gaps(k, before)):
                doc = before  # settled: the first reading is the one that was compared with the page
                break
            if arm == steps[-1] or (before is None and not why):
                break
            if FULL in why:
                doc, price, _ = self.read(steps[-1], k)
                return doc, price, steps[-1]  # decided from the words on the page, before any small reading
            before = doc
        return doc, usd, arm


FULL = "needs the full reading"
# Opus sorts for every setup. Haiku sorts for $0.026 less a document, but split long contracts it should have left whole.
SETUPS: list[tuple[str, str, tuple[str, ...]]] = [  # name, who sorts, who reads
    ("Opus, today's prompt", "opus", ("full.opus",)),
    ("Sonnet, today's prompt", "opus", ("full.sonnet",)),
    ("Haiku, today's prompt", "opus", ("full.haiku",)),
    ("Opus, template + values only", "opus", ("short.opus",)),
    ("Sonnet, template + values only", "opus", ("short.sonnet",)),
    ("Haiku, template + values only", "opus", ("short.haiku",)),
    ("Hybrid: Haiku, checked, else Opus", "opus", ("short.haiku", "full.opus")),
    ("Hybrid: Haiku, Sonnet agrees, else Opus", "opus", ("short.haiku", "short.sonnet", "full.opus")),
    ("Hybrid: Haiku, Haiku agrees, else Opus", "opus", ("short.haiku", "full.haiku", "full.opus")),
    ("Hybrid: Haiku, Haiku agrees, else Sonnet", "opus", ("short.haiku", "full.haiku", "full.sonnet")),
]


def main() -> None:
    b = Bench.load()
    learned = [cost(B.OPUS, b.full[f"full.opus/{k}"]["usage"]) for k in b.of("learn")]
    print(f"learned from {len(learned)} documents that Opus read for ${sum(learned):.2f}")
    for part, title in (("test", "The benchmark"), ("fresh", "Drawn at random, of whatever form")):
        keys = b.of(part)
        if keys:
            table(b, title, keys)


def table(b: Bench, title: str, keys: list[str]) -> None:
    pages = sum(b.docs[k]["pages"] for k in keys)
    print(f"\n{title}: {len(keys)} documents, {pages} pages")
    print(f"{'setup':42}{'$/doc':>8}{'$/page':>8}{'values right':>14}{'docs right':>11}  settled by")
    for name, sorter, steps in SETUPS:
        if any(f"{arm}/{keys[0]}" not in (b.full if arm.startswith("full") else b.short) for arm in steps):
            continue  # not asked on these documents
        res, usd, by = [], 0.0, Counter()
        for k in keys:
            doc, price, last = b.cascade(k, steps)
            res.append(b.marks(k, doc))
            usd += price + b.answer(f"sort.{sorter}", k)[1]
            by[last] += 1
        wrong = Counter(p.split(".")[-1] for m in res for p, _, _ in m.wrong)
        print(f"{name:42}{usd / len(keys):>8.4f}{usd / pages:>8.4f}{sum(m.right for m in res):>8}/{sum(m.total for m in res)}{sum(m.perfect for m in res):>8}/{len(keys)}"
              f"  {dict(by)}{'  wrong: ' + str(dict(wrong)) if wrong else ''}")
