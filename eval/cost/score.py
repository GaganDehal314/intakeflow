"""Templates, second readers and the comparison table. `python eval/cost/bench.py score` replays the kept answers."""

from __future__ import annotations

import json
import pickle
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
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


IMPORTANT = {"header.gross_amount", "header.flight_start", "header.flight_end", "line.amount", "line.channel"}


def tagger(samples: dict[str, list[ly.Sample]]) -> Any:
    """The machine learning reader, trained on the same Opus readings the templates come from."""
    from intakeflow.tagger import Tagger

    return Tagger.train(B.types()["broadcast_order"], [(s.words, s.document) for ss in samples.values() for s in ss if s.words.source != "none"])


def main() -> None:
    dt, docs = B.types()["broadcast_order"], B.documents("test")
    full, short = answers("full"), answers("short")
    docs, words = marked(docs)
    print(f"{'setup':22}{'docs':>5}{'$/doc':>9}{'values right':>14}{'all right':>10}{'lines missed':>13}{'extra':>6}")
    for arm in ("full.opus", "full.sonnet", "full.haiku", "short.opus", "short.sonnet", "short.haiku", "plain.haiku"):
        got = full if arm.startswith("full") else short
        keys = [k for k in docs if f"{arm}/{k}" in got]
        if not keys:
            continue
        res, usd = [], 0.0
        for k in keys:
            a = got[f"{arm}/{k}"]
            read = full_reading(dt, a["answer"]) if arm.startswith("full") else rd.to_document(dt, a["answer"])
            res.append(M.compare(dt, docs[k], read))
            usd += cost(B.MODELS[arm.split(".")[1]], a["usage"])
        n = len(keys)
        print(f"{arm:22}{n:>5}{usd / n:>9.4f}{sum(m.right for m in res) / sum(m.total for m in res):>14.2%}{sum(m.perfect for m in res):>10}"
              f"{sum(m.missed for m in res):>13}{sum(m.extra for m in res):>6}")
        print("   ", Counter(p.split(".")[-1] for m in res for p, _, _ in m.wrong).most_common(6))
