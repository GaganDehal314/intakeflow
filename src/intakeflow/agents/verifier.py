"""Verifier agent: a second, independent reading of the values that matter.

The model's own confidence is a weak signal for a misread digit. This agent reads
the document again without seeing the first answer, for the fields that reach the
ERP or drive a rule, and code compares the two. Disagreement lowers confidence and
raises a flag; agreement changes nothing.
"""

from __future__ import annotations

import re
from typing import Any

from ..config import DocumentType, FieldDef
from ..instructions import Instructions
from ..llm import nullable, pdf_block, strict_object, text_block
from ..models import ExtractedDocument, Flag, InboundMessage, is_empty
from .base import AgentContext
from .extraction import _describe, _field_schema

SYSTEM = """You check documents for {tenant}. Read the attached {doc_name} carefully, character by
character, and report only these fields. Another person has read it separately and the two
readings will be compared, so report exactly what is printed and use null when a field is
absent or you cannot read it.

HEADER FIELDS
{header}

LINE ITEM FIELDS (one entry per line, in document order; skip subtotal, tax and freight rows)
{lines}
{extra}"""

CHECKED = {"string", "number", "integer", "date", "enum"}


def _same(kind: str, a: Any, b: Any) -> bool:
    if is_empty(a) or is_empty(b):
        return is_empty(a) and is_empty(b)
    if kind in ("number", "integer"):
        try:
            return abs(float(a) - float(b)) <= 0.005
        except (TypeError, ValueError):
            pass
    norm = lambda v: re.sub(r"[^A-Z0-9]", "", str(v).upper())  # noqa: E731
    return norm(a) == norm(b)


class VerifierAgent:
    name = "verifier"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx

    def needed(self, scanned: bool) -> bool:
        mode = self.ctx.cfg.agents.verify
        return mode == "always" or (mode == "scans" and scanned)

    def run(self, dt: DocumentType, clean_pdf: bytes, msg: InboundMessage, doc: ExtractedDocument,
            important: set[str], instructions: Instructions = Instructions()) -> list[Flag]:
        def pick(fields: list[FieldDef], level: str) -> list[FieldDef]:
            # Long free text differs in wording without being wrong, so only codes and amounts are compared.
            return [f for f in fields if f.type in CHECKED and (f.required or f"{level}.{f.name}" in important)
                    and not re.search(r"description|notes|instructions|_name$|terms|ship_via", f.name)]

        header, lines = pick(dt.header_fields, "header"), pick(dt.line_item_fields, "line")
        if not header and not lines:
            return []
        value = lambda f: nullable(_field_schema(f)["properties"]["value"]["anyOf"][0])  # noqa: E731
        schema = strict_object({
            "header": strict_object({f.name: value(f) for f in header}),
            "line_items": {"type": "array", "items": strict_object({f.name: value(f) for f in lines})},
        }) if lines else strict_object({"header": strict_object({f.name: value(f) for f in header})})
        out = self.ctx.llm.structured(
            task="verify", agent=self.ctx.cfg.agents.verifier,
            system=SYSTEM.format(tenant=self.ctx.cfg.tenant, doc_name=dt.name.replace("_", " "), header=_describe(header),
                                 lines=_describe(lines), extra=dt.extraction_instructions) + instructions.prompt(self.ctx.cfg.tenant),
            content=[text_block(f"Covering email:\nFrom: {msg.sender}\nSubject: {msg.subject}\n{msg.body[:4000]}"),
                     pdf_block(clean_pdf), text_block("Report the fields.")],
            schema=schema)
        flags: list[Flag] = []

        def compare(fields: list[FieldDef], first: dict, second: dict, prefix: str) -> None:
            for f in fields:
                fv, other = first.get(f.name), second.get(f.name)
                if fv is None or _same(f.type, fv.value, other):
                    continue
                fv.confidence = min(fv.confidence, 0.5)
                shown = lambda v: "nothing" if is_empty(v) else f"'{v}'"  # noqa: E731
                flags.append(Flag(code="readings_differ", severity="warning", field=f"{prefix}.{f.name}", agent=self.name,
                                  message=f"Two readings differ: {shown(fv.value)} and {shown(other)}",
                                  details={"second_reading": other}))

        compare(header, doc.header, out.get("header", {}), "header")
        second = out.get("line_items", []) or []
        if lines and len(second) != len(doc.lines):
            flags.append(Flag(code="line_count_differs", severity="error", agent=self.name,
                              message=f"Two readings found different numbers of lines: {len(doc.lines)} and {len(second)}"))
        else:
            for i, (a, b) in enumerate(zip(doc.lines, second)):
                compare(lines, a, b, f"lines[{i}]")
        return flags
