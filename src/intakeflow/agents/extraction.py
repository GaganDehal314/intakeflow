"""Extraction agent: reads the cleaned document and returns every configured
field with a confidence score and the evidence it was read from.

The output schema is generated from the tenant's field definitions, so adding
or renaming a field is a config change only. Layout-agnostic: no templates.
"""

from __future__ import annotations

import re
from typing import Any

from ..config import DocumentType, FieldDef
from ..llm import nullable, pdf_block, strict_object, text_block
from ..models import ExtractedDocument, FieldValue, Flag, InboundMessage, PageInfo
from .base import AgentContext

ADDRESS_PARTS = ["name", "attention", "line1", "line2", "city", "state", "postal_code", "country", "phone"]

SYSTEM = """You extract structured data from business documents for {tenant}'s ERP.
Documents come from many senders and layouts: system-generated PDFs, faxes, scans
(sometimes skewed or low quality) and handwritten forms. Never rely on a fixed layout;
read the document the way an experienced customer-service rep would.

Document type: {doc_name}
{doc_description}

HEADER FIELDS
{header_fields}

LINE ITEM FIELDS (one entry per ordered line, in document order)
{line_fields}

RULES
- Extract only what the document (or the covering email) states. Never invent or
  compute a value that is not there; use null when absent. Do not copy a value from a
  different field to fill a gap (e.g. do not reuse bill-to as ship-to unless the
  document says to ship to the billing address).
- confidence: your calibrated probability (0-1) that the value is exactly right.
  Use < 0.8 for anything hard to read, handwritten, partially cut off, or inferred
  from context. Use < 0.5 for guesses.
- evidence: the short verbatim text the value came from. page: 1-based page number.
- Dates: ISO 8601 (YYYY-MM-DD). If the year is missing or the format is ambiguous
  (03/04), choose the most plausible reading and lower confidence.
- Numbers: plain numbers without currency symbols or thousands separators.
- Units of measure: as written on the document (EA, CS, BX/12, "case of 24", etc.).
- Item identifiers: copy exactly, preserving dashes, leading zeros and suffixes. When a
  line shows both the buyer's part number and the seller's item number, put each in its
  field. Descriptions may wrap onto several printed lines: join them.
- Shipping notes: capture carrier, service level, freight terms and any third-party or
  collect account numbers in their fields if configured, otherwise in notes.
- Skip subtotal, tax, freight and discount rows as line items unless configured.
- Ignore boilerplate terms and conditions.
- Report anything a human should double-check in `ambiguities` (conflicting values,
  illegible text, changed quantities, cross-outs, "see attached", price discrepancies
  printed on the document, multiple ship-to addresses, etc.). Set impact to
  "affects_order" only when getting it wrong could put a wrong customer, address, item,
  quantity, unit, price, date or shipping instruction on the order; everything else
  (observations, assumptions about optional fields, contact details) is "minor".
  Do not repeat what low confidence scores already say.
{extra}"""


def _field_schema(f: FieldDef) -> dict[str, Any]:
    if f.type == "address":
        base: dict[str, Any] = strict_object({p: nullable({"type": "string"}) for p in ADDRESS_PARTS})
    elif f.type == "number":
        base = {"type": "number"}
    elif f.type == "integer":
        base = {"type": "integer"}
    elif f.type == "boolean":
        base = {"type": "boolean"}
    elif f.type == "enum":
        base = {"type": "string", "enum": list(f.enum_values or [])}
    else:  # string, date
        base = {"type": "string"}
    return strict_object(
        {
            "value": nullable(base),
            "confidence": {"type": "number"},
            "page": nullable({"type": "integer"}),
            "evidence": nullable({"type": "string"}),
        }
    )


def _describe(fields: list[FieldDef]) -> str:
    if not fields:
        return "(none)"
    lines = []
    for f in fields:
        t = f.type if f.type != "enum" else f"one of {f.enum_values}"
        if f.type == "date":
            t = "date (YYYY-MM-DD)"
        s = f"- {f.name} [{t}{', required' if f.required else ''}]: {f.description}"
        if f.aliases:
            s += f" Often labelled: {', '.join(f.aliases)}."
        lines.append(s)
    return "\n".join(lines)


def build_schema(dt: DocumentType) -> dict[str, Any]:
    props: dict[str, Any] = {
        "header": strict_object({f.name: _field_schema(f) for f in dt.header_fields}),
    }
    if dt.line_item_fields:
        props["line_items"] = {
            "type": "array",
            "items": strict_object({f.name: _field_schema(f) for f in dt.line_item_fields}),
        }
    props["ambiguities"] = {
        "type": "array",
        "items": strict_object({"field": {"type": "string"}, "issue": {"type": "string"},
                                "impact": {"type": "string", "enum": ["affects_order", "minor"]}}),
    }
    props["document_notes"] = {"type": "string"}
    return strict_object(props)


def _field_path(name: str | None, doc: ExtractedDocument) -> str | None:
    """The model's name for a field as our path, so a click on the note finds it."""
    if not name:
        return None
    path = re.sub(r"^(?:header\.)?(?:line_items|lines)\[(\d+)\]", r"lines[\1]", name.strip())
    if path.split(".")[0] in doc.header:
        path = f"header.{path}"
    m = re.match(r"lines\[(\d+)\]", path)
    known = int(m[1]) < len(doc.lines) if m else path.startswith("header.")
    return path if known else None


class ExtractionAgent:
    name = "extractor"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx
        self._cache: dict[str, tuple[str, dict]] = {}

    def _prompt(self, dt: DocumentType) -> tuple[str, dict]:
        if dt.name not in self._cache:
            system = SYSTEM.format(
                tenant=self.ctx.cfg.tenant,
                doc_name=dt.name,
                doc_description=dt.description,
                header_fields=_describe(dt.header_fields),
                line_fields=_describe(dt.line_item_fields),
                extra=("\nTENANT-SPECIFIC INSTRUCTIONS\n" + dt.extraction_instructions) if dt.extraction_instructions else "",
            )
            self._cache[dt.name] = (system, build_schema(dt))
        return self._cache[dt.name]

    def run(
        self, dt: DocumentType, clean_pdf: bytes, msg: InboundMessage, pages: list[PageInfo]
    ) -> tuple[ExtractedDocument, list[Flag]]:
        system, schema = self._prompt(dt)
        from .. import pdf as pdfu

        page_notes = ""
        if any(p.handwritten for p in pages):
            page_notes += "\nNote: parts of this document are handwritten."
        kept = pdfu.kept_pages(pages)
        removed = [p for p in pages if p not in kept]
        if removed:
            # Tell the model why page counts printed on the document won't match what it sees.
            page_notes += (
                f"\nNote: the original file had {len(pages)} pages; only the {len(kept)} relevant ones are attached. "
                "Removed before extraction: " + ", ".join(f"page {p.index + 1} ({p.role.replace('_', ' ')})" for p in removed)
                + ". Do not report the removed pages as missing. Page numbers in your answer refer to the attached pages in order."
            )
        content = [
            text_block(
                "Covering email (may contain the PO number, ship date or other instructions):\n"
                f"From: {msg.sender}\nSubject: {msg.subject}\n{msg.body[:4000]}{page_notes}"
            ),
            pdf_block(clean_pdf),
            text_block(f"Extract the {dt.name} from this document."),
        ]
        out = self.ctx.llm.structured(
            task="extract", agent=self.ctx.cfg.agents.extractor, system=system, content=content, schema=schema
        )
        doc = ExtractedDocument(document_type=dt.name, notes=out.get("document_notes", ""))
        for f in dt.header_fields:
            doc.header[f.name] = FieldValue(**(out.get("header", {}).get(f.name) or {}))
        for item in out.get("line_items", []) or []:
            doc.lines.append({f.name: FieldValue(**(item.get(f.name) or {})) for f in dt.line_item_fields})
        doc.line_resolved = [{} for _ in doc.lines]
        # Map page numbers from the cleaned PDF back to the original file, so reviewers land on the right page.
        orig = [p.index + 1 for p in kept]
        for fv in [*doc.header.values(), *(v for ln in doc.lines for v in ln.values())]:
            if fv.page and 1 <= fv.page <= len(orig):
                fv.page = orig[fv.page - 1]
        flags = [
            Flag(code="extractor_note", severity="warning" if a.get("impact", "affects_order") == "affects_order" else "info",
                 message=a["issue"], field=_field_path(a["field"], doc), agent=self.name)
            for a in out.get("ambiguities", []) or []
        ]
        return doc, flags
