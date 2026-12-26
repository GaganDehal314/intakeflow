"""One self-contained web page that shows a pack to a buyer: `intakeflow showcase --pack bill_of_lading`.

Nothing on it is typed in by hand. The labeled documents run through the real pipeline on the answers the
model gave earlier, and the page shows what came out: the document, what was read, what was stopped and why,
and the file the buyer's system would receive. Words for the reader are in the pack's showcase.yaml.
"""

from __future__ import annotations

import base64
import io
import json
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from .agents.validation import label, show
from .config import TenantConfig, _expand
from .demo import TEMPLATES, run_demo, sample_sets
from .erp import render_body
from .evaluate import run_eval
from .highlights import highlight_boxes
from .models import Job, is_empty
from .pdf import render_page_png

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


def _document(p: Any, job: Job, spec: dict[str, Any]) -> dict[str, Any]:
    assert job.document is not None
    doc = job.document
    pdf = p.jobs.load_file(job.sha256)
    boxes = highlight_boxes(job, pdf)
    dt = p.cfg.doc_type(job.document_type)
    header = {f.name: f for f in dt.header_fields}
    names = [n for n in spec.get("summary") or header if n in header]
    # Yes/no services are worth a row only when the answer is yes.
    names += [n for n, f in header.items() if f.type == "boolean" and n not in names and doc.header[n].value]
    enums = {f.name for f in dt.header_fields + dt.line_item_fields if f.type == "enum"}

    def text(name: str, v: Any) -> str:
        if isinstance(v, (int, float)) and name.endswith(("price", "amount", "_total", "_due")):
            return f"{v:,.2f}"
        t = _text(v)
        return t[:1].upper() + t[1:] if name in enums else t

    words = spec.get("labels") or {}
    fields = [{"path": f"header.{n}", "label": words.get(n, label(n)), "value": text(n, doc.header[n].value), "sure": doc.header[n].confidence} for n in names
              if not is_empty(doc.header[n].value)]
    fields += [{"path": "", "label": lab, "value": _text(doc.resolved[k]), "sure": 1, "yours": True} for k, lab in (spec.get("resolved") or {}).items() if doc.resolved.get(k)]
    known = [f.name for f in dt.line_item_fields]
    columns = [c for c in spec.get("line_columns") or known if c in known and any(not is_empty(ln[c].value) for ln in doc.lines)]
    preset = spec.get("preset") if job.document_type == "purchase_order" else None
    sent = _erp_request(p, job, preset) if preset else p.exporter.render(job)[0].decode(errors="replace")
    return {
        "id": job.message_id.removeprefix("demo-") + (f"-{job.meta['part']['number']}" if job.meta.get("part") else ""),
        "case": job.message_id.removeprefix("demo-"),
        "file": job.attachment_name,
        "status": job.status,
        "pages": [{"src": _jpeg(render_page_png(pdf, pg.index, dpi=150, rotation=pg.rotation, max_side=1700)), "n": pg.index + 1} for pg in job.pages],
        "boxes": boxes,
        "flags": [{"code": f.code, "severity": f.severity, "message": f.message, "path": f.field or ""} for f in job.flags if f.severity != "info"],
        "fields": fields,
        "columns": [words.get(c, label(c)) for c in columns],
        "lines": [[{"path": f"lines[{i}].{c}", "value": text(c, ln[c].value)} for c in columns] for i, ln in enumerate(doc.lines)],
        "output": sent,
        "output_name": None if preset else p.exporter.filename(job, p.cfg.outputs[job.document_type]),
        "cost": (job.meta.get("llm_usage") or {}).get("cost_usd"),
        "scan": any(not pg.has_text_layer for pg in job.pages),
    }


def collect(pack: str) -> dict[str, Any]:
    """Everything the page shows, from a run of the pack's labeled set."""
    template, cases = sample_sets()[pack]
    spec = yaml.safe_load(cases.with_name("showcase.yaml").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        measured = run_eval(TEMPLATES / template / "config.yaml", cases, Path(tmp) / "eval", replay=cases.with_name("recordings.json"))
        p = run_demo(Path(tmp) / "demo", pack)
        cfg: TenantConfig = p.cfg
        jobs = sorted(p.jobs.list(limit=1000), key=lambda j: j.created_at)
        read = [j for j in jobs if j.document is not None]
        docs = [_document(p, j, spec) for j in read]
    order = {k: i for i, k in enumerate(spec.get("featured") or {})}
    docs.sort(key=lambda d: order.get(d["case"], len(order)))
    for d in docs:
        d["story"] = (spec.get("featured") or {}).get(d["case"], "")
    stopped = Counter(code for d in docs if d["status"] == "needs_review" for code in {f["code"] for f in d["flags"] if f["severity"] == "error"})
    s = measured["summary"]["all"]
    # Documents published by others, measured separately (eval/public/results.yaml). Absent from an installed package.
    outside = cases.parents[2] / "public" / "results.yaml"
    found = yaml.safe_load(outside.read_text(encoding="utf-8")) if outside.exists() else {}
    costs = [d["cost"] for d in docs if d["cost"] is not None]
    return {
        **{k: spec[k] for k in ("page_title", "title", "intro", "documents", "document", "sender", "system", "colors", "calculator", "notes", "pilot", "clear")},
        "currency": spec.get("currency", "$"),
        "public": found.get(spec.get("public"), None),
        "docs": docs,
        "stops": [{"code": c, "count": n, **(spec["stops"].get(c) or {"title": label(c), "why": ""})} for c, n in stopped.most_common()],
        "totals": {"files": len({j.sha256 for j in jobs}), "documents": len(docs), "through": sum(d["status"] == "exported" for d in docs),
                   "stopped": sum(d["status"] == "needs_review" for d in docs), "ignored": sum(j.status == "ignored" for j in jobs),
                   "scans": sum(d["scan"] for d in docs), "values": s["values_checked"], "right": s["values_right"], "silent": s["silent_errors"],
                   "cost": round(sum(costs) / len(costs), 4) if costs else None, "model": cfg.agents.extractor.model,
                   "economy": cfg.agents.reading == "economy", "small": [m.model for m in (cfg.agents.reader, cfg.agents.confirmer) if m]},
    }


def build_page(pack: str) -> str:
    import html

    data = collect(pack)
    page = Path(__file__).with_name("showcase.html").read_text(encoding="utf-8")
    c = data.pop("colors")
    fill = {"PAGE_TITLE": data["page_title"], "TITLE": data["title"], "INTRO": data["intro"], "PILOT": data["pilot"], "SYSTEM": data["system"], "DOCUMENT": data["document"], "DOCUMENTS": data["documents"],
            "DOCUMENTS_CAP": data["documents"][:1].upper() + data["documents"][1:], "MONEY": {"$": "dollars", "€": "euros"}[data["currency"]]}
    for k, v in fill.items():
        page = page.replace(f"[[{k}]]", html.escape(" ".join(v.split())))
    for k, v in c.items():
        page = page.replace(f"[[color.{k}]]", v)
    # "</" would end the script element early, wherever a document contains it.
    return page.replace("[[DATA]]", json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/"))
