"""Economical reading: the cheapest reader that can be trusted with a document reads it.

    known form, rules learned  ->  read by code, no model            (reading.mode: hybrid)
    otherwise                  ->  a small model, short answer, told where things are on this form
    any check fails            ->  the full extractor, exactly as with reading.mode: full

A small model is trusted only as far as code can confirm it. What it read must be printed
on the page, sums that always hold must hold, rules learned for this form must agree, and it
must not have said it was unsure. See docs/COST.md for what this saves.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any

from .. import einvoice
from .. import layouts as ly
from .. import pdf as pdfu
from .. import tagger as tagging
from ..config import DocumentType, FieldDef
from ..llm import nullable, pdf_block, strict_object, text_block
from ..models import ExtractedDocument, FieldValue, InboundMessage, Job, PageInfo, is_empty
from ..words import DocumentWords, as_text, document_words
from .base import AgentContext
from .extraction import ADDRESS_PARTS, _describe

log = logging.getLogger(__name__)

RULES_AFTER = 3  # documents of a form before code alone may read it
FORM_SAMPLES = 5  # documents a form is learned from
TAGGER_SAMPLES = 9  # documents of a type before the word reader is trained
LEARN_FROM = 60  # newest documents of a type that are looked at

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


# ----------------------------------------------------------------- the forms a company already receives


@dataclass
class Form:
    """One sender's form, learned from documents that were read before."""

    name: str
    samples: list[ly.Sample]
    body: dict[str, Any]
    static: dict[str, float]


@dataclass
class Known:
    """What is known about one document type: its forms, and the word reader trained on all of them."""

    forms: list[Form] = field(default_factory=list)
    tagger: Any = None
    built_from: tuple[str, ...] = ()


def build(dt: DocumentType, samples: list[ly.Sample], use_tagger: bool = True) -> Known:
    """Group documents by form and learn each form. Newest first, so a redesigned form replaces the old one."""
    groups: list[list[ly.Sample]] = []
    for s in samples:
        for g in groups:
            if len(g) < FORM_SAMPLES and ly.similarity(ly.static_words(g), s.words) >= ly.bar(len(g)):
                g.append(s)
                break
        else:
            groups.append([s])
    out = Known(built_from=tuple(s.key for s in samples))
    for g in groups:
        try:
            out.forms.append(Form(g[0].key, g, ly.learn(dt, g), ly.static_words(g)))
        except Exception:  # noqa: BLE001 - a form that cannot be learned is read without a template
            log.exception("could not learn a form of %s", dt.name)
    if use_tagger and len(samples) >= TAGGER_SAMPLES and tagging.available():
        out.tagger = tagging.Tagger.train(dt, [(s.words, s.document) for s in samples])
    return out


def recognize(known: Known, words: DocumentWords) -> Form | None:
    best = max(known.forms, key=lambda f: ly.similarity(f.static, words), default=None)
    return best if best and ly.similarity(best.static, words) >= ly.bar(len(best.samples)) else None


class EconomyReader:
    """Reads a document at the lowest cost that code can vouch for. Returns None when only the full reading will do."""

    name = "reader"

    def __init__(self, ctx: AgentContext, jobs: Any = None):
        self.ctx = ctx
        self.jobs = jobs
        self._known: dict[str, Known] = {}
        self._lock = threading.Lock()

    def refresh(self, dt: DocumentType) -> Known:
        """Learn from the newest released documents whose values can be trusted: read in full, or corrected or approved by a
        person. A cheap reading nobody looked at teaches nothing, so a mistake cannot confirm itself."""
        if self.jobs is None:
            return self._known.get(dt.name) or Known()
        teach = [j for j in self.jobs.list(status="exported", limit=400, document_type=dt.name) if j.document and j.sha256 and teaches(j)][:LEARN_FROM]
        ids = tuple(f"{j.id}:{j.updated_at.isoformat()}" for j in teach)
        with self._lock:
            now = self._known.get(dt.name)
            if now and now.built_from == ids:
                return now
            cached = {s.key: s for f in (now.forms if now else []) for s in f.samples}
            samples = []
            for j, i in zip(teach, ids):
                s = cached.get(i)
                if s is None:
                    data = self.jobs.load_file(j.sha256)
                    if data is None:
                        continue
                    s = ly.Sample(document_words(pdfu.clean_pdf(data, j.pages)), j.document, i)
                if s.words.source != "none":
                    samples.append(s)
            built = build(dt, samples)
            built.built_from = ids
            self._known[dt.name] = built
            return built

    def run(self, dt: DocumentType, clean_pdf: bytes, msg: InboundMessage, pages: list[PageInfo], important: set[str],
            source: bytes | None = None) -> tuple[ExtractedDocument | None, dict[str, Any]]:
        """The document, or None with the reasons why it needs the full reading."""
        if any(p.handwritten for p in pages):
            return None, {"doubts": ["handwriting"]}
        words = document_words(clean_pdf)
        xml = einvoice.embedded_xml(source) if source else None
        if xml:
            doc = einvoice.read(dt, xml)
            wanted = [n for level, table in (("header", "header"), ("line", "lines")) for n in einvoice.unread(dt, table) if f"{level}.{n}" in important]
            against = einvoice.differs(dt, doc, words) if doc else ["the embedded invoice data is incomplete"]
            if doc and not wanted and not against:
                return doc, {"form": None, "by": "embedded data"}
            if doc and against:  # the sender's own two versions disagree: the page is read in full and a person can compare
                return None, {"form": None, "doubts": against}
        known = self._known.get(dt.name) or self.refresh(dt)
        form = recognize(known, words)
        info: dict[str, Any] = {"form": form.name if form else None}
        body = form.body if form else None
        if form and len(form.samples) >= RULES_AFTER and ly.can_read(body):
            try:
                return ly.read(dt, body, words).document, {**info, "by": "rules"}
            except ly.Declined as e:
                info["rules"] = str(e)
        agent = self.ctx.cfg.agents.reader
        answer = self.ctx.llm.structured(task="read", agent=agent, system=short_system(self.ctx.cfg.tenant, dt), schema=short_schema(dt),
                                         content=short_content(dt, clean_pdf, words, msg, ly.hints(body)))
        doc = to_document(dt, answer, words)
        second = known.tagger.read(dt, words) if known.tagger and form else None
        found = doubts(dt, doc, words, answer, body, important, second)
        if found:
            return None, {**info, "doubts": found[:20]}
        return doc, {**info, "by": agent.model}


def teaches(job: Job) -> bool:
    by = (job.meta.get("reading") or {}).get("by", "full")
    return by == "full" or bool(job.corrections) or bool(job.meta.get("approved_by"))
