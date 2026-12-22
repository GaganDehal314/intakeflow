"""Standalone building blocks, runnable and testable on their own.

1. Extraction only (the document-AI MVP): PDF/image in -> structured fields out.
   No inbox, no ERP reference data, no matching, no export. Needs only the
   field definitions (a full tenant config or a small fields file).

       intakeflow extract po.pdf                       # built-in purchase-order fields
       intakeflow extract po.pdf -f my_fields.yaml --csv out.csv

2. Inbox only: connect to a mailbox and show / download what would be processed,
   without running any agent and without marking anything (unless asked).

       intakeflow inbox -s inbox.yaml --download ./pulled

   `inbox.yaml` may contain just a `sources:` list, so a client's IT contact can
   verify mailbox access before anything else is configured.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import TypeAdapter

from . import pdf as pdfu
from .config import AgentsConfig, DocumentType, SourceConfig, TenantConfig, _expand, load_config
from .llm import LLM, build_llm, track_usage
from .models import Attachment, InboundMessage

DEFAULT_TEMPLATE = Path(__file__).parent / "templates" / "purchase_order" / "config.yaml"


# ---------------------------------------------------------------- extraction only


def load_fields(path: Path | None) -> tuple[list[DocumentType], AgentsConfig]:
    """Accepts a full tenant config, or a file with only `document_types:` (and optional `agents:`)."""
    raw = yaml.safe_load((path or DEFAULT_TEMPLATE).read_text())
    raw = _expand(raw)
    types = TypeAdapter(list[DocumentType]).validate_python(raw["document_types"])
    agents = AgentsConfig.model_validate(raw.get("agents") or {})
    return types, agents


def extract_file(
    path: Path,
    types: list[DocumentType],
    agents: AgentsConfig,
    llm: LLM | None = None,
    doc_type: str | None = None,
    sender: str = "",
    subject: str = "",
    body: str = "",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """The first (usually only) document in a file. See `extract_documents`."""
    return extract_documents(path, types, agents, llm, doc_type, sender, subject, body, data_dir)[0]


def extract_documents(
    path: Path,
    types: list[DocumentType],
    agents: AgentsConfig,
    llm: LLM | None = None,
    doc_type: str | None = None,
    sender: str = "",
    subject: str = "",
    body: str = "",
    data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Every document found in a file: triage (scans, several pages) or classification, then extraction."""
    from .agents import AgentContext, ClassifierAgent, ExtractionAgent, TriageAgent
    from .agents.triage import split_pages
    from .reference import ReferenceStore

    cfg = TenantConfig(
        tenant="standalone",
        document_types=types,
        outputs={t.name: {"columns": [{"name": "x"}], "destinations": []} for t in types},
        agents=agents,
    )
    llm = llm or build_llm(agents, data_dir or Path("."))
    ctx = AgentContext(cfg=cfg, llm=llm, refs=ReferenceStore(cfg))
    att = Attachment(filename=path.name, content_type=pdfu.guess_type(path.name), data=path.read_bytes())
    msg = InboundMessage(source="file", message_id=path.name, sender=sender, subject=subject, body=body,
                         attachments=[att])
    data = pdfu.to_pdf(att)
    pages = pdfu.inspect_pages(data, agents.max_pages)
    triage = TriageAgent(ctx)
    groups: list[tuple[str | None, list[Any]]] = []
    classification = None
    if triage.needed(pages):
        pages = triage.run(data, pages, msg)
        if agents.split_documents and doc_type is None:
            groups = [(t, g) for t, g in split_pages(pages) if t is not None]
            if not groups and all(p.document_type for p in pages):
                return [{"file": path.name, "document_type": None, "classification": None}]
    if not groups:
        if doc_type is None:
            if len(types) == 1:
                doc_type = types[0].name
            else:
                classification = ClassifierAgent(ctx).run(msg, [att], [data])[0]
                doc_type = classification["document_type"]
                if doc_type == "none":
                    return [{"file": path.name, "document_type": None, "classification": classification}]
        groups = [(doc_type, pages)]

    out = []
    for name, group in groups:
        dt = cfg.doc_type(name or "")
        with track_usage() as usage:
            doc, flags = ExtractionAgent(ctx).run(dt, pdfu.clean_pdf(data, group), msg, group)
        out.append({
            "file": path.name,
            "document_type": dt.name,
            "classification": classification,
            "pages": [p.model_dump() for p in group],
            "header": {k: v.model_dump() for k, v in doc.header.items()},
            "lines": [{k: v.model_dump() for k, v in ln.items()} for ln in doc.lines],
            "notes": doc.notes,
            "ambiguities": [{"field": f.field, "issue": f.message} for f in flags],
            "usage": usage.as_dict(agents.pricing),
        })
    return out


def _flat(v: Any) -> Any:
    if isinstance(v, dict):
        return "; ".join(f"{k}={x}" for k, x in v.items() if x not in (None, ""))
    return "" if v is None else v


def write_extraction_csv(results: list[dict], out: Path) -> None:
    """One row per line item (header values repeated) with raw extracted values: no ERP mapping."""
    rows, cols = [], ["file", "document_type"]
    for r in results:
        if not r.get("document_type"):
            continue
        head = {f"header.{k}": _flat(v["value"]) for k, v in r["header"].items()}
        for k in head:
            cols.append(k) if k not in cols else None
        lines = r["lines"] or [{}]
        for i, ln in enumerate(lines, 1):
            row = {"file": r["file"], "document_type": r["document_type"], **head, "line": i if r["lines"] else ""}
            for k, v in ln.items():
                row[f"line.{k}"] = _flat(v["value"])
                if f"line.{k}" not in cols:
                    cols.append(f"line.{k}")
            rows.append(row)
    if "line" not in cols:
        cols.insert(2 + sum(c.startswith("header.") for c in cols), "line")
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- inbox only


def load_sources(path: Path) -> tuple[list, Path]:
    raw = _expand(yaml.safe_load(path.read_text()))
    sources = TypeAdapter(list[SourceConfig]).validate_python(raw.get("sources") or [])
    return sources, path.resolve().parent


def build_source_connectors(sources: list, base: Path) -> list:
    from .connectors import build_connectors

    shim = TenantConfig.model_construct(sources=sources, base_dir=str(base))
    return build_connectors(shim)


def inbox_check(sources: list, base: Path, limit: int = 10, download: Path | None = None,
                mark: str | None = None) -> list[dict]:
    """Fetch (read-only by default) and describe messages. Returns a report per source."""
    report = []
    for conn in build_source_connectors(sources, base):
        entry: dict[str, Any] = {"source": conn.name, "ok": True, "messages": []}
        try:
            msgs = conn.fetch(limit=limit)
        except Exception as e:
            entry.update(ok=False, error=f"{type(e).__name__}: {e}")
            report.append(entry)
            continue
        for m in msgs:
            atts = []
            for a in m.attachments:
                info = {"filename": a.filename, "content_type": a.content_type, "bytes": len(a.data),
                        "supported": pdfu.is_supported(a)}
                if info["supported"]:
                    try:
                        pdf = pdfu.to_pdf(a)
                        pages = pdfu.inspect_pages(pdf)
                        info["pages"] = len(pages)
                        info["text_layer"] = all(p.has_text_layer for p in pages)
                    except Exception as e:
                        info["error"] = f"cannot open: {e}"
                if download is not None:
                    d = download / _safe(m.message_id)
                    d.mkdir(parents=True, exist_ok=True)
                    (d / _safe(a.filename)).write_bytes(a.data)
                    info["saved_to"] = str(d / _safe(a.filename))
                atts.append(info)
            if download is not None:
                d = download / _safe(m.message_id)
                d.mkdir(parents=True, exist_ok=True)
                (d / "message.json").write_text(json.dumps(
                    {"sender": m.sender, "subject": m.subject, "received_at": m.received_at.isoformat(),
                     "body": m.body}, indent=2))
            entry["messages"].append({"id": m.message_id, "sender": m.sender, "subject": m.subject,
                                      "received_at": m.received_at.isoformat(), "attachments": atts})
            if mark:
                conn.mark(m.message_id, mark)  # type: ignore[arg-type]
        report.append(entry)
    return report


def _safe(s: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:120] or "item"
