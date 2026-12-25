"""Economical reading: the cheapest reader that can be trusted with a document reads it.

    known form, rules learned  ->  read by code, no model            (reading.mode: hybrid)
    otherwise                  ->  a small model, short answer, told where things are on this form
    any check fails            ->  the full extractor, exactly as with reading.mode: full

A small model is trusted only as far as code can confirm it. What it read must be printed
on the page, sums that always hold must hold, rules learned for this form must agree, and it
must not have said it was unsure. See docs/COST.md for what this saves.
"""

from __future__ import annotations

import re
from typing import Any

from .. import layouts as ly
from ..config import DocumentType, FieldDef
from ..llm import nullable, pdf_block, strict_object, text_block
from ..models import ExtractedDocument, FieldValue, InboundMessage, is_empty
from ..words import DocumentWords, as_text
from .extraction import ADDRESS_PARTS, _describe

SYSTEM = """You copy data from business documents into {tenant}'s ERP fields.

Document type: {doc_name}
{doc_description}

HEADER FIELDS
{header_fields}

LINE ITEM FIELDS (one entry per line, in document order)
{line_fields}

RULES
- Report only what the document or the covering email states. Use null when a value is absent. Never compute, guess, or
  copy a value from another field.
- Dates as YYYY-MM-DD. Numbers without currency signs or thousands separators. Units and item numbers exactly as printed.
- Join descriptions that wrap over several printed lines. Subtotal, tax, freight and discount rows are not line items
  unless a field or an instruction below asks for them.
- unsure: the names of fields you could not read with certainty (header.po_number, lines[2].quantity). Empty if none.
- problems: what a person must look at before this is used: values that contradict each other, corrections by hand,
  text you cannot read. A few words each. Empty if none; do not describe the document.
{extra}"""


def _value_schema(f: FieldDef) -> dict[str, Any]:
    base: dict[str, Any]
    if f.type == "address":
        base = strict_object({p: nullable({"type": "string"}) for p in ADDRESS_PARTS})
    elif f.type == "enum":
        base = {"type": "string", "enum": list(f.enum_values or [])}
    else:
        base = {"type": {"number": "number", "integer": "integer", "boolean": "boolean"}.get(f.type, "string")}
    return nullable(base)


def short_schema(dt: DocumentType) -> dict[str, Any]:
    """The values alone: no evidence, page or confidence per value. Those are most of a full answer's tokens."""
    props: dict[str, Any] = {"header": strict_object({f.name: _value_schema(f) for f in dt.header_fields})}
    if dt.line_item_fields:
        props["line_items"] = {"type": "array", "items": strict_object({f.name: _value_schema(f) for f in dt.line_item_fields})}
    props["unsure"] = {"type": "array", "items": {"type": "string"}}
    props["problems"] = {"type": "array", "items": {"type": "string"}}
    return strict_object(props)


def short_system(tenant: str, dt: DocumentType) -> str:
    return SYSTEM.format(tenant=tenant, doc_name=dt.name, doc_description=dt.description, header_fields=_describe(dt.header_fields),
                         line_fields=_describe(dt.line_item_fields),
                         extra=("\nTENANT-SPECIFIC INSTRUCTIONS\n" + dt.extraction_instructions) if dt.extraction_instructions else "")


def short_content(dt: DocumentType, pdf: bytes, words: DocumentWords, msg: InboundMessage, template: str, handwritten: bool = False) -> list[dict]:
    """Text instead of page images when the file has a text layer; the template of a known form after the document."""
    out = [text_block(f"Covering email:\nFrom: {msg.sender}\nSubject: {msg.subject}\n{msg.body[:4000]}")]
    if words.source == "text" and not handwritten:
        out.append(text_block(f"The document, as text with its columns kept apart:\n{as_text(words)}"))
    else:
        out.append(pdf_block(pdf))
    ask = f"Report the fields of this {dt.name}."
    if template:
        ask = ("This sender's form is known. On earlier documents the values were found here:\n"
               f"{template}\nIf this document differs, go by the document.\n\n{ask}")
    out.append(text_block(ask))
    return out


def to_document(dt: DocumentType, answer: dict[str, Any], words: DocumentWords | None = None) -> ExtractedDocument:
    unsure = {re.sub(r"^line_items", "lines", str(u)).removeprefix("header.") for u in answer.get("unsure") or []}
    at = _Finder(words)

    def value(f: FieldDef, v: Any, path: str) -> FieldValue:
        if is_empty(v):
            return FieldValue(value=None, confidence=0.6 if path in unsure else 0.95)
        page, evidence = at.find(f, v)
        return FieldValue(value=v, confidence=0.6 if path in unsure else 0.97, page=page, evidence=evidence)

    doc = ExtractedDocument(document_type=dt.name)
    head = answer.get("header") or {}
    doc.header = {f.name: value(f, head.get(f.name), f.name) for f in dt.header_fields}
    for i, row in enumerate(answer.get("line_items") or []):
        doc.lines.append({f.name: value(f, row.get(f.name), f"lines[{i}].{f.name}") for f in dt.line_item_fields})
    doc.line_resolved = [{} for _ in doc.lines]
    return doc


class _Finder:
    """Is a value printed on the page, and where?"""

    def __init__(self, words: DocumentWords | None):
        self.words = words if words and words.source != "none" else None
        self.flat = ""
        self.pages: list[int] = []
        self.figures: set[float] = set()
        self.dates: dict[str, tuple[int, str]] = {}
        if self.words:
            for ln in self.words.lines:
                t = ly.norm(ln.text())
                self.flat += t
                self.pages += [ln.page + 1] * len(t)
                for comma in (False, True):
                    self.figures |= {round(abs(v), 6) for v in ly.numbers(ln.text(), comma)}
                for m in ly.DATE.finditer(ln.text()):
                    for f in ly.DATE_FORMATS:
                        d = ly.to_date(m.group(), f)
                        if d:
                            self.dates.setdefault(d, (ln.page + 1, m.group()))

    def find(self, f: FieldDef, v: Any) -> tuple[int | None, str | None]:
        if not self.words or f.type in ("enum", "boolean"):
            return None, None
        if f.type == "date":
            return self.dates.get(str(v)[:10], (None, None))
        text = (v.get("line1") or v.get("name") or "") if isinstance(v, dict) else f"{v:g}" if isinstance(v, float) else str(v)
        i = self.flat.find(ly.norm(text)) if ly.norm(text) else -1
        return (self.pages[i], text) if i >= 0 else (None, None)

    def printed(self, f: FieldDef, v: Any) -> bool:
        if self.words is None:
            return False
        if f.type in ("number", "integer"):
            n = round(abs(float(v)), 6)
            return n in self.figures or ly.norm(f"{n:g}") in self.flat
        if f.type == "date":
            return str(v)[:10] in self.dates
        if f.type == "address":
            return all(ly.norm(x) in self.flat for k, x in v.items() if x and k in ("name", "line1", "city", "postal_code"))
        if f.type == "string":  # joined from wrapped lines: every word has to be there
            return ly.norm(v) in self.flat or all(ly.norm(w) in self.flat for w in str(v).split())
        return True


def doubts(dt: DocumentType, doc: ExtractedDocument, words: DocumentWords, answer: dict[str, Any], body: dict[str, Any] | None,
           important: set[str], second: ExtractedDocument | None = None) -> list[str]:
    """Reasons not to trust a small model's reading. Empty: code could confirm it."""
    out = [f"unsure: {u}" for u in answer.get("unsure") or [] if _matters(dt, str(u), important)]
    out += [f"noticed: {p[:80]}" for p in answer.get("problems") or []]
    at = _Finder(words)
    care = lambda level, f: f.required or f"{level}.{f.name}" in important  # noqa: E731
    out += [f"{f.name} is missing" for f in dt.header_fields if f.required and is_empty(doc.header[f.name].value)]
    if dt.line_item_fields and not doc.lines:
        out.append("no lines")
    for f in dt.header_fields:
        v = doc.header[f.name].value
        if care("header", f) and not is_empty(v) and not at.printed(f, v):
            out.append(f"{f.name} was not found on the page")
    for i, row in enumerate(doc.lines):
        for f in dt.line_item_fields:
            v = row[f.name].value
            if f.required and is_empty(v):
                out.append(f"line {i + 1}: {f.name} is missing")
            elif care("line", f) and not is_empty(v) and not at.printed(f, v):
                out.append(f"line {i + 1}: {f.name} was not found on the page")
    if body:
        out += ly.failed_checks(dt, body.get("checks") or [], doc)
        if words.source == "text":
            out += _against_rules(dt, doc, words, body)
    if second:
        out += _against(dt, doc, second, important)
    return out


def _matters(dt: DocumentType, name: str, important: set[str]) -> bool:
    field = name.split(".")[-1]
    return any(f.name == field and (f.required or f"{lv}.{f.name}" in important)
               for lv, fs in (("header", dt.header_fields), ("line", dt.line_item_fields)) for f in fs)


def _against_rules(dt: DocumentType, doc: ExtractedDocument, words: DocumentWords, body: dict[str, Any]) -> list[str]:
    """Rules may cover only part of a form; what they do cover has to agree."""
    out = []
    for f in dt.header_fields:
        rule = body["header"].get(f.name)
        if not rule:
            continue
        try:
            v, _ = ly._run_header(f, rule, words)
        except ly.Declined:
            continue
        if v is not None and not ly.same_value(f.type, v, doc.header[f.name].value):
            out.append(f"{f.name}: the form's usual place says otherwise")
    if body.get("table"):
        try:
            n = len(ly._read_table(dt, body["table"], words)[0])
            if n != len(doc.lines):
                out.append(f"{len(doc.lines)} lines read, {n} on the page")
        except ly.Declined:
            pass
    return out


def _against(dt: DocumentType, doc: ExtractedDocument, second: ExtractedDocument, important: set[str]) -> list[str]:
    """Where a second reader found something else. Names and descriptions are left to the check that they are printed:
    two readers often stop at a different word, and that is no reason to doubt either."""
    care = lambda level, f: (f.required or f"{level}.{f.name}" in important) and f.type != "address"  # noqa: E731
    out = []
    for f in dt.header_fields:
        a, b = doc.header[f.name].value, second.header.get(f.name)
        if care("header", f) and b and not is_empty(b.value) and not _agree(f, a, b.value):
            out.append(f"{f.name}: a second reader says {str(b.value)[:30]!r}")
    if not second.lines:
        return out
    if len(second.lines) != len(doc.lines):
        out.append(f"{len(doc.lines)} lines read, a second reader found {len(second.lines)}")
        return out
    for i, (row, other) in enumerate(zip(doc.lines, second.lines)):
        for f in dt.line_item_fields:
            b = other.get(f.name)
            if care("line", f) and b and not is_empty(b.value) and not _agree(f, row[f.name].value, b.value):
                out.append(f"line {i + 1}: {f.name}: a second reader says {str(b.value)[:30]!r}")
    return out


def _agree(f: FieldDef, a: Any, b: Any) -> bool:
    if f.type == "string" and not (re.search(r"\d", str(b)) and " " not in str(b).strip()):
        return True  # a name, not a number or code
    return ly.same_value(f.type, a, b)
