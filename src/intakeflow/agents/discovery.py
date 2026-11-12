"""Schema discovery agent (onboarding).

Given a handful of sample documents, the client's ERP import template (just
its header row, optionally a sample row) and the column names of their
reference exports, propose a starting tenant configuration: the fields to
extract, their types and label aliases, and a column-by-column mapping into
the ERP import file. The client then edits the YAML instead of starting
from a blank page.
"""

from __future__ import annotations

from typing import Any

from ..config import AgentModel
from ..llm import LLM, nullable, pdf_block, strict_object, text_block

FIELD_TYPES = ["string", "number", "integer", "date", "boolean", "address"]

SYSTEM = """You configure a document-to-ERP automation product for a new client.
From sample documents and the client's ERP import file layout, design:
1. header_fields and line_item_fields to extract. Use snake_case names. Cover every
   piece of information the ERP import needs, plus anything a rep would need to
   check the order (e.g. totals, notes, buyer contact). Prefer generic names that
   apply across all senders (po_number, not acme_po). Add aliases: label variants
   seen on the samples.
2. output_columns: for EVERY ERP import column, in order, its source:
   - header.<field> / line.<field> for extracted values,
   - resolved.<key> / line.resolved.<key> for values that must come from ERP master
     data matching (customer number, ship-to code, internal item number, ERP UOM);
     name the key after the ERP concept (customer_id, ship_to_id, item_number, uom),
   - null with a constant `value` for fixed values (order type, company code),
   - null with value null if unknown (the client fills it in).
   Give a date `format` (strftime) when the ERP sample shows a date format.
3. matchers_needed: the master-data lookups the mapping relies on."""


def discovery_schema() -> dict[str, Any]:
    field = strict_object(
        {
            "name": {"type": "string"},
            "type": {"type": "string", "enum": FIELD_TYPES},
            "description": {"type": "string"},
            "required": {"type": "boolean"},
            "aliases": {"type": "array", "items": {"type": "string"}},
        }
    )
    return strict_object(
        {
            "document_type": strict_object({"name": {"type": "string"}, "description": {"type": "string"},
                                            "classification_hints": {"type": "array", "items": {"type": "string"}}}),
            "header_fields": {"type": "array", "items": field},
            "line_item_fields": {"type": "array", "items": field},
            "output_columns": {
                "type": "array",
                "items": strict_object(
                    {
                        "name": {"type": "string"},
                        "source": nullable({"type": "string"}),
                        "value": nullable({"type": "string"}),
                        "format": nullable({"type": "string"}),
                    }
                ),
            },
            "layout": {"type": "string", "enum": ["line_per_row", "header_detail", "header_only"]},
            "matchers_needed": {
                "type": "array",
                "items": strict_object({"name": {"type": "string"}, "description": {"type": "string"},
                                        "level": {"type": "string", "enum": ["header", "line"]}}),
            },
            "notes": {"type": "string"},
        }
    )


def discover(
    llm: LLM,
    agent: AgentModel,
    samples: list[tuple[str, bytes]],
    erp_template: str | None,
    reference_columns: dict[str, list[str]],
    hint: str = "",
) -> dict[str, Any]:
    content: list[dict] = []
    for name, data in samples[:5]:
        content.append(text_block(f"Sample document: {name}"))
        content.append(pdf_block(data))
    if erp_template:
        content.append(text_block(f"ERP import file template (header row and any sample rows):\n{erp_template[:6000]}"))
    if reference_columns:
        content.append(text_block("Reference tables the client can export:\n" + "\n".join(
            f"- {t}: {', '.join(cols)}" for t, cols in reference_columns.items())))
    if hint:
        content.append(text_block(f"Client notes: {hint}"))
    content.append(text_block("Propose the configuration."))
    return llm.structured(task="discover", agent=agent, system=SYSTEM, content=content, schema=discovery_schema())


def to_config(proposal: dict[str, Any], tenant: str) -> dict[str, Any]:
    """Turn a proposal into a tenant YAML skeleton."""
    dt = proposal["document_type"]
    clean = lambda fs: [{k: v for k, v in f.items() if v not in ("", [], False) or k == "name"} for f in fs]  # noqa: E731
    cols = []
    for c in proposal["output_columns"]:
        col: dict[str, Any] = {"name": c["name"]}
        if c.get("source"):
            col["source"] = c["source"]
        if c.get("value") is not None:
            col["value"] = c["value"]
        if c.get("format"):
            col["format"] = c["format"]
        cols.append(col)
    return {
        "tenant": tenant,
        "sources": [{"type": "folder", "path": "./inbox"}],
        "document_types": [
            {
                "name": dt["name"],
                "description": dt["description"],
                "classification_hints": dt["classification_hints"],
                "header_fields": clean(proposal["header_fields"]),
                "line_item_fields": clean(proposal["line_item_fields"]),
            }
        ],
        "reference": {"tables": {}, "matchers": []},
        "rules": [],
        "outputs": {
            dt["name"]: {
                "layout": proposal["layout"],
                "filename": f"{dt['name']}_{{job_id}}.csv",
                "columns": cols,
                "destinations": [{"type": "folder", "path": "./out/erp_import"}],
            }
        },
        "_todo": {
            "matchers_needed": proposal["matchers_needed"],
            "notes": proposal["notes"],
        },
    }
