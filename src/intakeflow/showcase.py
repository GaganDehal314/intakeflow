"""The demo for a meeting with one buyer, as one self-contained web page: `intakeflow showcase --pack bill_of_lading`.

It goes through one document in the order a buyer cares about: the paper as it arrives, the one value that does not fit and who
decides it, the finished entry, the buyer's own numbers, and a trial on their own documents. The other sample documents are one click
away and can be shown the same way.

Nothing on it is typed in by hand. The labeled documents run through the real pipeline on the answers the model gave earlier, and every
decision offered on the page is carried out in that pipeline too, so the entry shown afterwards is the one the product would send.
Words for the reader are in the pack's showcase.yaml.
"""

from __future__ import annotations

import base64
import io
import itertools
import json
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from .agents.validation import label, show
from .config import _expand
from .demo import TEMPLATES, run_demo, sample_sets
from .erp import render_body
from .evaluate import run_eval
from .highlights import highlight_boxes
from .models import Job, is_empty
from .pdf import render_page_png
from .safe_eval import safe_eval

PAGE_WIDTH = 1100


def _jpeg(png: bytes) -> str:
    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGB")
    if img.width > PAGE_WIDTH:
        img = img.resize((PAGE_WIDTH, round(img.height * PAGE_WIDTH / img.width)), Image.Resampling.LANCZOS)
    r, g, b = img.split()
    if r.tobytes() == g.tobytes() == b.tobytes():
        img = r  # a gray scan is a third smaller this way
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=68, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def _text(v: Any) -> str:
    if is_empty(v):
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, dict):
        city = " ".join(str(v[k]) for k in ("state", "postal_code") if v.get(k))
        return ", ".join(str(x) for x in (v.get("name"), v.get("line1"), v.get("line2"), v.get("city"), city, v.get("country")) if x)
    return str(show(v))


def _erp_request(p: Any, job: Job, preset: str) -> str:
    """The order as the preset would post it, with the preset's own defaults for sales area, order type and so on."""
    raw = yaml.safe_load((Path(__file__).parent / "presets" / f"{preset}.yaml").read_text(encoding="utf-8"))
    d = raw["outputs"][job.document_type]["destinations"][0]
    body = render_body(_expand(d["body"]), {**p.exporter.context(job), "lookup": p.ctx.refs.lookup})
    return f"{d.get('method', 'POST')} {d['url']}\n\n" + json.dumps(body, indent=2, ensure_ascii=False, default=str)


def _webp(png: bytes, width: int, quality: int) -> str:
    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("RGB")
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="WEBP", quality=quality, method=6)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode()


ARRIVED = {"pen": "Filled in by hand", "photo": "Photo", "scan": "Scan or fax", "sheet": "Spreadsheet", "mail": "Written in a mail", "pdf": "PDF with text"}


def arrived(job: Job) -> str:
    """How the document came in, in words for the reader."""
    name = job.attachment_name.lower()
    if name.endswith((".xlsx", ".xls", ".csv")):
        return ARRIVED["sheet"]
    if name.startswith("email") or name.endswith((".eml", ".txt", ".html")):
        return ARRIVED["mail"]
    if any(p.handwritten for p in job.pages):
        return ARRIVED["pen"]
    if name.endswith((".jpg", ".jpeg", ".png", ".heic")):
        return ARRIVED["photo"]
    return ARRIVED["scan" if any(not p.has_text_layer for p in job.pages) else "pdf"]


def expression_env(job: Job) -> dict[str, Any]:
    """What the expressions in showcase.yaml can use: the names the rules have."""
    assert job.document is not None
    return {**job.document.to_plain(), "line": {}, "meta": {"document_type": job.document_type}}


def amounts(spec: dict[str, str], job: Job, env: dict[str, Any]) -> dict[str, float]:
    """Per reason, the money or weight in question. A reason without an expression has no amount."""
    out: dict[str, float] = {}
    for f in job.flags:
        if f.severity == "error" and f.code in spec:
            i = _line_of(f.field)
            out[f.code] = out.get(f.code, 0) + float(safe_eval(spec[f.code], {**env, "line": env["lines"][i] if i is not None else {}}))
    return {k: round(v, 2) for k, v in out.items()}


def _line_of(path: str | None) -> int | None:
    m = re.match(r"lines\[(\d+)\]", path or "")
    return int(m[1]) if m else None


def _say(text: str, env: dict[str, Any]) -> str:
    """Fill in the braces of a sentence: {expression}, or {expression|2} for two decimals."""
    def value(m: re.Match) -> str:
        v = safe_eval(m[1], env)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return f"{v:,.{m[2]}f}" if m[2] else f"{v:,.10g}"
        if isinstance(v, list):
            return " or ".join(filter(None, (", ".join(v[:-1]), v[-1]))) if v else "none"
        return _text(v)
    return re.sub(r"\{(.+?)(?:\|(\d))?\}", value, text)


def _around(env: dict[str, Any], i: int | None, values: dict[str, str]) -> dict[str, Any]:
    """The surroundings of one stop: the line it is on, what was found in the records for it, and the named values."""
    line = env["lines"][i] if i is not None else {}
    e = {**env, "line": line, "own": line.get("resolved") or {}, "n": None if i is None else line.get("line_number") or i + 1}
    for k, x in values.items():
        e[k] = safe_eval(str(x), e)
    return e


def _questions(job: Job, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """One question for each kind of problem on the document, asked about its first occurrence."""
    env, out = expression_env(job), {}
    stakes = amounts(spec["dashboard"].get("stake") or {}, job, env)
    for f in job.flags:
        if f.severity != "error":
            continue
        if f.code in out:
            out[f.code]["more"].append(f.message)
            continue
        s = spec["stops"][f.code]
        e = _around(env, _line_of(f.field), s.get("values") or {})
        choices = [{"do": "fix", "label": _say(s["fix"]["label"], e), "note": _say(s["fix"]["note"], e)}] if s.get("fix") else []
        choices += [{"do": "accept", "label": _say(s["accept"], e)}, {"do": "back", "label": s.get("back") or spec["back"]}]
        out[f.code] = {"code": f.code, "path": f.field or "", "message": f.message, "more": [], "title": s["title"], "why": s["why"], "who": s["who"], "ask": _say(s["ask"], e),
                       "paper": [_say(x, e) for x in s["paper"]], "ours": [_say(x, e) for x in s["ours"]], "stake": stakes.get(f.code), "unit": safe_eval(spec["dashboard"]["unit"], e), "choices": choices}
    return list(out.values())


def _corrected(job: Job, code: str, spec: dict[str, Any]) -> dict[str, Any]:
    """The document as a reviewer would save it after choosing the correction for every problem of this kind."""
    assert job.document is not None
    s, env, doc = spec["stops"][code], expression_env(job), job.document.model_dump()
    for f in job.flags:
        if f.code != code:
            continue
        i = _line_of(f.field)
        e = _around(env, i, s.get("values") or {})
        for path, x in s["fix"]["set"].items():
            level, name = path.split(".", 1)
            v = safe_eval(str(x), e)
            (doc["lines"][i] if level == "line" else doc["header"])[name].update(value=v, confidence=1.0)
            (env["lines"][i] if level == "line" else env["header"])[name] = v  # the next expression builds on it
    return doc


def _document(p: Any, job: Job, spec: dict[str, Any], sharp: bool = False) -> dict[str, Any]:
    assert job.document is not None
    dt = p.cfg.doc_type(job.document_type)
    header = {f.name: f for f in dt.header_fields}
    enums = {f.name for f in dt.header_fields + dt.line_item_fields if f.type == "enum"}
    words = spec.get("labels") or {}
    preset = spec.get("preset") if job.document_type == "purchase_order" else None

    def text(name: str, v: Any) -> str:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and name.endswith(("price", "amount", "_total", "_due")):
            return f"{v:,.2f}"
        t = _text(v)
        return t[:1].upper() + t[1:] if name in enums else t

    doc = job.document
    names = [n for n in spec.get("summary") or header if n in header]
    # Yes/no services are worth a row only when the answer is yes.
    names += [n for n, f in header.items() if f.type == "boolean" and n not in names and doc.header[n].value]
    known = [f.name for f in dt.line_item_fields]
    columns = [c for c in spec.get("line_columns") or known if c in known and any(not is_empty(ln[c].value) for ln in doc.lines)]

    def entry(job: Job) -> dict[str, str]:
        assert job.document is not None
        out = {f"header.{n}": text(n, job.document.header[n].value) for n in names}
        return out | {f"lines[{i}].{c}": text(c, ln[c].value) for i, ln in enumerate(job.document.lines) for c in columns}

    def sent(job: Job) -> str:
        return _erp_request(p, job, preset) if preset else p.exporter.render(job)[0].decode(errors="replace")

    first = entry(job)
    questions = _questions(job, spec)
    asked = {q["path"] for q in questions}
    ends: dict[str, Any] = {}  # what each set of decisions leads to, worked out by the pipeline
    before = job.model_copy(deep=True)
    if questions:
        for picks in itertools.product(*[[c["do"] for c in q["choices"] if c["do"] != "back"] for q in questions]):
            p.jobs.save(before.model_copy(deep=True))
            now = p.jobs.get(job.id)
            for q, do in zip(questions, picks):
                if do == "fix":
                    now = p.update_document(job.id, _corrected(now, q["code"], spec), actor="demo")
                    left = {f.code for f in now.flags if f.severity == "error"}
                    known_codes = {x["code"] for x in questions}
                    if q["code"] in left or left - known_codes:
                        raise ValueError(f"{job.message_id}: after the correction of {q['code']} the product still objects: {sorted(left)}")
            now = p.approve(job.id, actor="demo", accept_errors="accept" in picks)
            if now.status != "exported":
                raise ValueError(f"{job.message_id}: {picks} ended as {now.status}: {now.error}")
            ends[" ".join(picks)] = {"changed": {k: v for k, v in entry(now).items() if v != first.get(k, "")}, "output": sent(now)}
        p.jobs.save(before)
    pdf = p.jobs.load_file(job.sha256)
    boxes = {k: b for k, b in highlight_boxes(before, pdf).items() if first.get(k) or k in asked}
    for q in questions:  # a value that is missing, or could not be found on the page: show its row instead
        row = [b for k, b in boxes.items() if k.startswith(q["path"].split(".")[0] + ".")] if q["path"].startswith("lines[") and q["path"] not in boxes else []
        if row := [b for b in row if b["page"] == row[0]["page"]]:
            parts = [x for b in row for x in b["boxes"]]
            x0, y0 = min(x[0] for x in parts), min(x[1] for x in parts)
            boxes[q["path"]] = {"page": row[0]["page"], "boxes": [[x0, y0, max(x[0] + x[2] for x in parts) - x0, max(x[1] + x[3] for x in parts) - y0]]}
    pngs = [(pg.index + 1, render_page_png(pdf, pg.index, dpi=200 if sharp else 150, rotation=pg.rotation, max_side=2300 if sharp else 1700)) for pg in before.pages]
    return {
        "id": job.message_id.removeprefix("demo-") + (f"-{job.meta['part']['number']}" if job.meta.get("part") else ""),
        "case": job.message_id.removeprefix("demo-"),
        "file": job.attachment_name,
        "status": before.status,
        "thumb": _webp(pngs[0][1], 230, 50),
        "pages": [{"src": _webp(png, *(1700, 72) if sharp else (1150, 55)), "n": n} for n, png in pngs],
        "boxes": boxes,
        "questions": questions,
        "ends": ends,
        "warnings": [f.message for f in before.flags if f.severity == "warning"],
        "fields": [{"path": f"header.{n}", "label": words.get(n, label(n)), "value": first[f"header.{n}"]} for n in names if first[f"header.{n}"] or f"header.{n}" in asked]
        + [{"path": "", "label": lab, "value": _text(doc.resolved[k]), "yours": True} for k, lab in (spec.get("resolved") or {}).items() if doc.resolved.get(k)],
        "columns": [{"name": c, "label": words.get(c, label(c)), "number": all(isinstance(ln[c].value, (int, float)) or is_empty(ln[c].value) for ln in doc.lines)} for c in columns],
        "lines": [[first[f"lines[{i}].{c}"] for c in columns] for i in range(len(doc.lines))],
        "output": sent(before) if not questions else None,
        "output_name": None if preset else p.exporter.filename(before, p.cfg.outputs[before.document_type]),
        "read": sum(not is_empty(v.value) and v.value is not False for part in (doc.header, *doc.lines) for v in part.values()),
        "arrived": arrived(before),
    }


def collect(pack: str) -> dict[str, Any]:
    """Everything the page shows, from a run of the pack's labeled set."""
    template, cases = sample_sets()[pack]
    spec = yaml.safe_load(cases.with_name("showcase.yaml").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        measured = run_eval(TEMPLATES / template / "config.yaml", cases, Path(tmp) / "eval", replay=cases.with_name("recordings.json"))
        p = run_demo(Path(tmp) / "demo", pack)
        jobs = sorted(p.jobs.list(limit=1000), key=lambda j: j.created_at)
        read = [j for j in jobs if j.document is not None]
        order = {k: i for i, k in enumerate(spec["featured"])}
        docs = [_document(p, j, spec, sharp=order.get(j.message_id.removeprefix("demo-")) == 0) for j in read]
    ways = list(ARRIVED.values())  # after the featured ones, the least orderly paper first
    docs.sort(key=lambda d: (order.get(d["case"], len(order)), ways.index(d["arrived"])))
    for d in docs:
        d["story"] = spec["featured"].get(d["case"], "")
    stopped = Counter(q["code"] for d in docs for q in d["questions"])
    s = measured["summary"]["all"]
    # Documents published by others, measured separately (eval/public/results.yaml). Absent from an installed package.
    outside = cases.parents[2] / "public" / "results.yaml"
    found = yaml.safe_load(outside.read_text(encoding="utf-8")) if outside.exists() else {}
    return {
        **{k: spec[k] for k in ("page_title", "title", "intro", "documents", "document", "sender", "system", "colors", "calculator", "notes", "pilot", "clear")}, "strength": spec.get("strength"),
        "currency": spec.get("currency", "$"),
        "stake_label": spec["dashboard"].get("stake_label") or "In question",
        "public": found.get(spec.get("public"), None),
        "docs": docs,
        "stops": [{"code": c, "count": n, "title": spec["stops"][c]["title"]} for c, n in stopped.most_common()],
        "totals": {"documents": len(docs), "through": sum(d["status"] == "exported" for d in docs), "stopped": sum(d["status"] == "needs_review" for d in docs),
                   "ignored": sum(j.status == "ignored" for j in jobs), "values": s["values_checked"], "right": s["values_right"], "silent": s["silent_errors"]},
    }


def build_page(pack: str) -> str:
    import html

    data = collect(pack)
    page = Path(__file__).with_name("showcase.html").read_text(encoding="utf-8")
    c = data.pop("colors")
    fill = {"PAGE_TITLE": data["page_title"], "TITLE": data["title"], "INTRO": data["intro"], "SENDER": data["sender"], "SYSTEM": data["system"], "DOCUMENT": data["document"], "DOCUMENTS": data["documents"],
            "DOCUMENTS_CAP": data["documents"][:1].upper() + data["documents"][1:], "MONEY": {"$": "dollars", "€": "euros"}[data["currency"]]}
    for k, v in fill.items():
        page = page.replace(f"[[{k}]]", html.escape(" ".join(v.split())))
    for k, v in c.items():
        page = page.replace(f"[[color.{k}]]", v)
    # "</" would end the script element early, wherever a document contains it.
    return page.replace("[[DATA]]", json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/"))
