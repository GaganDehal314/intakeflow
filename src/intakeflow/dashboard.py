"""One self-contained dashboard per pack for the person who runs the desk: `intakeflow dashboard --pack invoice_matching`.

It answers what went through, what waits and why, what is at stake, and what to expect next. Like the showcase page it is worked out
from a run of the pack's labeled documents through the real pipeline, on the answers the model gave earlier. What each pack counts is
in the `dashboard` block of its showcase.yaml, written in the expression language of the rules.
"""

from __future__ import annotations

import html
import json
import re
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from .agents.validation import label
from .demo import TEMPLATES, run_demo, sample_sets
from .evaluate import run_eval
from .models import Job
from .pdf import render_page_png
from .safe_eval import safe_eval
from .showcase import _jpeg, _text

ARRIVED = {"pen": "Filled in by hand", "photo": "Photo", "scan": "Scan", "sheet": "Spreadsheet", "pdf": "PDF with text"}
COPIES = "duplicate"  # rules whose name starts like this: the document is a copy, so its amount is not counted again


def _arrived(job: Job) -> str:
    name = job.attachment_name.lower()
    if name.endswith((".xlsx", ".xls", ".csv")):
        return "sheet"
    if any(p.handwritten for p in job.pages):
        return "pen"
    if name.endswith((".jpg", ".jpeg", ".png", ".heic")):
        return "photo"
    return "scan" if any(not p.has_text_layer for p in job.pages) else "pdf"


def _env(job: Job) -> dict[str, Any]:
    assert job.document is not None
    return {**job.document.to_plain(), "line": {}, "meta": {"document_type": job.document_type}}


def _number(v: Any) -> float | None:
    return None if v is None else round(float(v), 2)


def _amounts(spec: dict[str, str], job: Job, env: dict[str, Any]) -> dict[str, float]:
    """Per reason, the money or weight in question. A reason without an expression has no amount."""
    out: dict[str, float] = defaultdict(float)
    for f in job.flags:
        if f.severity == "error" and f.code in spec:
            m = re.match(r"lines\[(\d+)\]", f.field or "")
            out[f.code] += float(safe_eval(spec[f.code], {**env, "line": env["lines"][int(m[1])] if m else {}}))
    return {k: round(v, 2) for k, v in out.items()}


def _parts(spec: dict[str, Any], env: dict[str, Any]) -> list[list[Any]]:
    """What one document adds to the pack's own chart: [name or date, amount]."""
    out: dict[Any, float] = defaultdict(float)
    for line in env["lines"] if spec.get("per") == "line" else [{}]:
        e = {**env, "line": line}
        if not safe_eval(str(spec.get("when", "True")), e):
            continue
        key, amount = safe_eval(spec["by"], e), safe_eval(spec["amount"], e)
        if key is None or not amount:
            continue
        if "days" in spec:
            key = (date.fromisoformat(str(key)[:10]) + timedelta(days=int(safe_eval(spec["days"], e)))).isoformat()
        out[str(key)] += float(amount)
    return [[k, round(v, 2)] for k, v in out.items()]


def _same_name(names: list[str]) -> dict[str, str]:
    """One spelling per sender: KELLER KG on a scan and Keller KG on a PDF are one company."""
    best: dict[str, str] = {}
    for n in names:
        k = n.casefold()
        if k not in best or best[k].isupper():
            best[k] = n
    return {n: best[n.casefold()] for n in names}


def collect(pack: str) -> dict[str, Any]:
    template, cases = sample_sets()[pack]
    spec = yaml.safe_load(cases.with_name("showcase.yaml").read_text(encoding="utf-8"))
    board, words = spec["dashboard"], spec.get("labels") or {}
    with tempfile.TemporaryDirectory() as tmp:
        report = run_eval(TEMPLATES / template / "config.yaml", cases, Path(tmp) / "eval", replay=cases.with_name("recordings.json"))
        checked = {r["id"]: [d for d in r["documents"] if d["status"] != "ignored"] for r in report["results"]}
        p = run_demo(Path(tmp) / "demo", pack)
        jobs = sorted(p.jobs.list(limit=1000), key=lambda j: j.created_at)
        docs = []
        for j in jobs:
            if j.document is None:
                continue
            env = _env(j)
            reasons = [f for f in j.flags if f.severity == "error"]
            head = {f.name: f for f in p.cfg.doc_type(j.document_type).header_fields}
            show = [n for n in spec["summary"] if n in head and j.document.header[n].value not in (None, "")]
            values = [c for c in checked[j.message_id.removeprefix("demo-")].pop(0)["checks"] if c["value"]]
            page = j.pages[0]
            docs.append({
                "id": j.id, "number": str(env["header"].get(board["number"]) or j.attachment_name), "sender": str(safe_eval(board["sender"], env)),
                "date": str(env["header"].get(board["date"]) or ""), "kind": _arrived(j), "held": j.status == "needs_review", "lines": len(env["lines"]),
                "copy": any(f.code.startswith(COPIES) for f in reasons),
                "size": _number(safe_eval(board["size"], env)), "unit": str(safe_eval(board["unit"], env)),
                "reasons": list(dict.fromkeys(f.code for f in reasons)), "messages": [f.message for f in reasons],
                "stake": _amounts(board.get("stake") or {}, j, env), "parts": _parts(board["chart"], env),
                "fields": [[words.get(n, label(n)), _text(j.document.header[n].value)] for n in show],
                "checked": len(values), "right": sum(c["ok"] for c in values),
                "page": _jpeg(render_page_png(p.jobs.load_file(j.sha256), page.index, dpi=90, rotation=page.rotation, max_side=1000)),
            })
        ignored = sum(j.status == "ignored" for j in jobs)
    names = _same_name([d["sender"] for d in docs])
    for d in docs:
        d["sender"] = names[d["sender"]]
        d["kind"] = ARRIVED[d["kind"]]
    codes = list(dict.fromkeys(c for d in docs if d["held"] for c in d["reasons"]))
    outside = cases.parents[2] / "public" / "results.yaml"
    found = yaml.safe_load(outside.read_text(encoding="utf-8")) if outside.exists() else {}
    chart = {k: board["chart"].get(k) for k in ("title", "note", "unit", "top")}
    return {
        **{k: spec[k] for k in ("documents", "document", "sender", "system", "clear", "calculator", "notes")}, "currency": spec.get("currency", "$"),
        "size_label": board["size_label"], "stake_label": board.get("stake_label"), "stake_note": board.get("stake_note"), "chart": {**chart, "dates": board["chart"].get("order") == "date"},
        "why": {c: spec["stops"].get(c) or {"title": label(c), "why": ""} for c in codes},
        "docs": docs, "ignored": ignored, "public": found.get(spec.get("public")), "colors": spec["colors"], "title": board["title"],
    }


def build_dashboard(pack: str) -> str:
    data = collect(pack)
    c = data.pop("colors")
    page = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    cap = data["documents"][:1].upper() + data["documents"][1:]
    for k, v in {"PAGE_TITLE": data["title"], "DOCUMENTS": data["documents"], "DOCUMENTS_CAP": cap, "SENDER": data["sender"], "MONEY": {"$": "dollars", "€": "euros"}[data["currency"]],
                 **{f"color.{k}": v for k, v in c.items()}}.items():
        page = page.replace(f"[[{k}]]", html.escape(v))
    return page.replace("[[DATA]]", json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/"))
