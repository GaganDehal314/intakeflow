"""Economy reading: every document is read by the cheapest reader that code can vouch for.

    invoice data embedded in the PDF      ->  read by code, no model
    a known form whose rules are learned  ->  read by code, no model
    anything else                         ->  a small model, values only, told where things are on this form
    code has a doubt                      ->  a second model reads it the same way; if both agree, that settles it
    they differ                           ->  the full extractor, as with `agents.reading: full`

What the small model read must be printed on the page and stay within its column, sums that always hold must hold, the rules
and the word reader learned from this company's earlier documents must not contradict it, and it must not have said it was
unsure. docs/COST.md has the measurements.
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
from ..instructions import Instructions
from ..llm import nullable, pdf_block, strict_object, text_block
from ..models import ExtractedDocument, FieldValue, InboundMessage, Job, PageInfo, is_empty
from ..words import WIDTH, DocumentWords, as_text, document_words
from .base import AgentContext
from .extraction import ADDRESS_PARTS, _describe

log = logging.getLogger(__name__)

RULES_AFTER = 3  # documents of a form before code alone may read it
FORM_SAMPLES = 5  # documents a form is learned from
TAGGER_SAMPLES = 9  # documents of a type before the word reader is trained
SURE = 0.9  # what the word reader has to be sure of before it raises a doubt
LEARN_FROM = 60  # newest documents of a type that are looked at

# Words that change what a document means. The small model's remarks are too many to act on, so code looks for these, and the
# full extractor, which can hold a document for a person, reads the page if a form never carried them before.
NOTICE = re.compile(r"(?i)\b(duplicate|cancel\w*|void(?:ed)?|supersed\w*|amend(?:ed|ment|ments)|modification|change order|incomplete|on hold|do not (?:ship|pay|process)|summary of changes|storno|gutschrift|anulad[oa]|annul\w*)\b")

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
{yes_no}- unsure: the names of fields you could not read with certainty (header.po_number, lines[2].quantity). Empty if none.
- problems: what a person must look at before this is used: values that contradict each other, corrections by hand,
  text you cannot read. A few words each. Empty if none; do not describe the document.
{extra}"""
YES_NO = "- A boolean field is false when nothing on the document marks it. Null only if its mark cannot be read.\n"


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


def short_system(tenant: str, dt: DocumentType, instructions: Instructions = Instructions()) -> str:
    return SYSTEM.format(tenant=tenant, doc_name=dt.name, doc_description=dt.description, header_fields=_describe(dt.header_fields),
                         line_fields=_describe(dt.line_item_fields),
                         yes_no=YES_NO if any(f.type == "boolean" for f in (*dt.header_fields, *dt.line_item_fields)) else "",
                         extra=("\nTENANT-SPECIFIC INSTRUCTIONS\n" + dt.extraction_instructions) if dt.extraction_instructions else "") + instructions.prompt(tenant)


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
        v = at.one_column(f, v)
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
        self.columns: list[str] = []
        self.pages: list[int] = []
        self.figures: set[float] = set()
        self.dates: dict[str, tuple[int, str]] = {}
        if self.words:
            for ln in self.words.lines:
                t = ly.norm(ln.text())
                self.flat += t
                self.columns += [ly.norm(ln.text(a, b)) for a, b in ln.segments]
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

    def crosses(self, f: FieldDef, v: Any) -> bool:
        """Does a text run from one column of a printed line into the next? A small model likes to add the time to the name."""
        if self.words is None or f.type != "string" or " " not in str(v).strip():
            return False
        t = ly.norm(v)
        return t in self.flat and not any(t in c for c in self.columns)

    def one_column(self, f: FieldDef, v: Any) -> Any:
        """The text without a time or number that stands in the next column. Anything else that crosses columns is left as it is."""
        if not self.crosses(f, v):
            return v
        words = str(v).split()
        for n in range(len(words) - 1, 0, -1):
            head = " ".join(words[:n])
            if _is_time(" ".join(words[n:])) and any(ly.norm(head) in c for c in self.columns):
                return head
        return v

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


def missing(dt: DocumentType, doc: ExtractedDocument) -> list[str]:
    """Required fields without a value."""
    out = [f"{f.name} is missing" for f in dt.header_fields if f.required and is_empty(doc.header[f.name].value)]
    if dt.line_item_fields and not doc.lines:
        out.append("no lines")
    return out + [f"line {i + 1}: {f.name} is missing" for i, row in enumerate(doc.lines) for f in dt.line_item_fields if f.required and is_empty(row[f.name].value)]


GENERIC = {"number", "no", "id", "code", "of", "the", "and"}  # say what kind of value it is, not which


def left_out(dt: DocumentType, doc: ExtractedDocument, words: DocumentWords, samples: list[ly.Sample] = []) -> list[str]:  # noqa: B006
    """Optional header fields that were read as empty although the page has their label with a value at it. Two small models
    can both pass over the same box. Not counted where an earlier document of the form had the same and was right to be empty."""
    out = []
    earlier = [" ".join(ly.norm(ln.text()) for ln in s.words.lines) for s in samples]
    for f in dt.header_fields:
        if f.required or f.type not in ("string", "date", "number", "integer") or not is_empty(doc.header[f.name].value):
            continue
        value = _at_label(f, words, earlier)
        if value and not any(is_empty((s.document.header.get(f.name) or FieldValue()).value) and _at_label(f, s.words) for s in samples):
            out.append(f"{f.name} is empty, but the page has {value[:30]!r} at its label")
    return out


def _at_label(f: FieldDef, words: DocumentWords, earlier: list[str] = []) -> str | None:  # noqa: B006
    """The first value that stands beside or under a label with this field's name or one of its aliases. What every earlier
    document of the form carries as well is the next label, not a value."""
    names = [set(re.findall(r"[a-z]+", n.lower())) - GENERIC for n in (f.name, *f.aliases)]
    names = [n for n in names if n]
    counted = bool(re.search(r"(^|_)(number|no)$", f.name))
    for i, ln in enumerate(words.lines):
        if ln.page > 1:  # labels of the whole document stand at its start; later pages are small print
            break
        for k, (a, b) in enumerate(ln.segments):
            label, _, rest = ln.text(a, b).partition(":")
            said = re.findall(r"[a-z]+", label.lower())
            if len(said) > 8 or (counted and not re.search(r"(?i)\b(no|nos|num|number|nr)\b|#", label)) or not any(all(any(w.startswith(n[:5]) for w in said) for n in name) for name in names):
                continue
            beside = [rest] if rest.strip() else [ln.text(*ln.segments[k + 1])] if k + 1 < len(ln.segments) else []
            under = []
            if not rest.strip():
                x0 = ln.words[a].x0 - 6
                x1 = ln.words[ln.segments[k + 1][0]].x0 - 6 if k + 1 < len(ln.segments) else WIDTH
                for below in words.lines[i + 1:i + 4]:
                    if below.page == ln.page and below.y - ln.y < 3 * ln.height:
                        under += [below.text(c, d) for c, d in below.segments if x0 <= below.words[c].x0 < x1]
            for v in (*beside, *under):
                if _fits(f, v) and not (earlier and all(ly.norm(v) in t for t in earlier)):
                    return v.strip()
    return None


def _fits(f: FieldDef, text: str) -> bool:
    """Could this be the value and not the next label?"""
    text = text.strip()
    if not text or text.endswith(":") or len(text.split()) > 8 or re.match(r"\d{1,2}[a-z]?\.\s", text) or not any(c.isalnum() for c in text):
        return False
    if f.type == "date":
        return bool(ly.DATE.search(text))
    if f.type in ("number", "integer"):
        return bool(ly.numbers(text, False)) and sum(c.isalpha() for c in text) <= 3
    return True


def unsettled(dt: DocumentType, a: ExtractedDocument, b: ExtractedDocument, gaps: list[str] = []) -> list[str]:  # noqa: B006
    """What a second model's reading leaves open. That two models both found nothing does not mean that nothing is there."""
    return differences(dt, a, b) or missing(dt, a) or gaps


def differences(dt: DocumentType, a: ExtractedDocument, b: ExtractedDocument) -> list[str]:
    """Every field two models read differently. A name counts as the same when one is part of the other."""
    if len(a.lines) != len(b.lines):
        return [f"{len(a.lines)} lines against {len(b.lines)}"]
    rows = [("", dt.header_fields, a.header, b.header)]
    rows += [(f"line {i + 1}: ", dt.line_item_fields, x, y) for i, (x, y) in enumerate(zip(a.lines, b.lines))]
    return [f"{at}{f.name}" for at, fields, x, y in rows for f in fields if not _same(f, x[f.name].value, y[f.name].value)]


def _same(f: FieldDef, a: Any, b: Any) -> bool:
    if is_empty(a) or is_empty(b):
        return is_empty(a) and is_empty(b)
    if ly.same_value(f.type, a, b):
        return True
    x, y = ly.norm(a), ly.norm(b)
    return f.type == "string" and not tagging.is_code(str(a)) and min(len(x), len(y)) >= 3 and (x in y or y in x)


def notices(words: DocumentWords, samples: list[ly.Sample]) -> list[str]:
    """Notices on this document that none of the earlier documents of its form carried. A notice stands on its own; the same
    words within a sentence are the small print."""
    def of(w: DocumentWords) -> set[str]:
        return {m.lower() for ln in w.lines for a, b in ln.segments if b - a <= 5 for m in NOTICE.findall(ln.text(a, b))}

    return sorted(of(words) - {n for s in samples for n in of(s.words)})


def _is_time(text: str) -> bool:
    """11:35 PM-12:35 XM, 7-9a, 630p-7p, 9.50: figures with no word among them."""
    rest = re.sub(r"(?i)(?<![a-z])(?:[ap]|[apnx]m)(?![a-z])", "", text)
    return any(c.isdigit() for c in rest) and not any(c.isalpha() for c in rest)


def doubts(dt: DocumentType, doc: ExtractedDocument, words: DocumentWords, answer: dict[str, Any], body: dict[str, Any] | None,
           important: set[str], second: ExtractedDocument | None = None) -> list[str]:
    """Reasons not to trust a small model's reading. Empty: code could confirm it."""
    out = [] if body else ["a form that was not learned yet"]
    out += [f"unsure: {u}" for u in answer.get("unsure") or [] if _matters(dt, str(u), important)]
    at = _Finder(words)
    care = lambda level, f: f.required or f"{level}.{f.name}" in important  # noqa: E731
    out += missing(dt, doc)
    always = (body or {}).get("always") or []
    out += [f"{f.name} is empty, but this form always had it" for f in dt.header_fields if f.name in always and not f.required and is_empty(doc.header[f.name].value)]
    for f in dt.header_fields:
        v = doc.header[f.name].value
        if care("header", f) and not is_empty(v) and not at.printed(f, v):
            out.append(f"{f.name} was not found on the page")
        elif care("header", f) and not is_empty(v) and at.crosses(f, v):
            out.append(f"{f.name} joins two columns")
    for i, row in enumerate(doc.lines):
        for f in dt.line_item_fields:
            v = row[f.name].value
            if care("line", f) and not is_empty(v) and not at.printed(f, v):
                out.append(f"line {i + 1}: {f.name} was not found on the page")
            elif care("line", f) and not is_empty(v) and at.crosses(f, v):
                out.append(f"line {i + 1}: {f.name} joins two columns")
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
    if body.get("table") and ly.can_read(body):
        try:
            n = len(ly._read_table(dt, body["table"], words)[0])
            if n != len(doc.lines):
                out.append(f"{len(doc.lines)} lines read, {n} on the page")
        except ly.Declined:
            pass
    return out


def _against(dt: DocumentType, doc: ExtractedDocument, second: ExtractedDocument, important: set[str]) -> list[str]:
    """Where the word reader found something else. It knows which words are amounts, dates and numbers far better than which
    line they belong to, so lines are compared as a whole: every amount read has to be an amount to it as well, and what it
    is sure of has to be among the values read. Names are left to the check that they are printed: two readers often stop at
    a different word, and that is no reason to doubt either."""
    care = lambda level, f: f.required or f"{level}.{f.name}" in important  # noqa: E731
    out = []
    for f in dt.header_fields:
        b = second.header.get(f.name)
        if care("header", f) and b and b.confidence >= SURE and _is_figure(f, b.value) and not ly.same_value(f.type, doc.header[f.name].value, b.value):
            out.append(f"{f.name}: a second reader says {str(b.value)[:30]!r}")
    if not second.lines:
        return out
    for f in dt.line_item_fields:
        if not care("line", f):
            continue
        given = [row[f.name].value for row in doc.lines if not is_empty(row[f.name].value)]
        read = {_key(v) for v in given if _is_figure(f, v)}
        if f.type == "string" and len(read) * 2 < len({_key(v) for v in given}):
            continue  # names, some of which happen to be short codes
        seen = [row[f.name] for row in second.lines if f.name in row and _is_figure(f, row[f.name].value)]
        more = {_key(v.value) for v in seen if v.confidence >= SURE} - read
        # A code the word reader did not notice says little; an amount or date it takes for something else says a lot.
        less = read - {_key(v.value) for v in seen} if f.type != "string" and seen else set()
        if more:
            out.append(f"lines: a second reader also found {f.name} {', '.join(sorted(more)[:3])}")
        if less:
            out.append(f"lines: a second reader does not take {', '.join(sorted(less)[:3])} for {f.name}")
    return out


def _is_figure(f: FieldDef, v: Any) -> bool:
    """A number, a date or a code, as opposed to a name."""
    return not is_empty(v) and (f.type in ("number", "integer", "date") or (f.type == "string" and tagging.is_code(str(v))))


def _key(v: Any) -> str:
    return f"{abs(v):.2f}" if isinstance(v, (int, float)) else re.sub(r"\.0+$", "", str(v).strip()).upper()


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
            source: bytes | None = None, instructions: Instructions = Instructions()) -> tuple[ExtractedDocument | None, dict[str, Any]]:
        """The document, or None with the reasons why it needs the full reading."""
        doc, info = self._read(dt, clean_pdf, msg, pages, important, source, instructions)
        if doc:  # page numbers of the original file, for the reviewer
            at = [p.index + 1 for p in pdfu.kept_pages(pages)]
            for v in [*doc.header.values(), *(v for row in doc.lines for v in row.values())]:
                if v.page and v.page <= len(at):
                    v.page = at[v.page - 1]
        return doc, info

    def _read(self, dt: DocumentType, clean_pdf: bytes, msg: InboundMessage, pages: list[PageInfo], important: set[str],
              source: bytes | None, instructions: Instructions) -> tuple[ExtractedDocument | None, dict[str, Any]]:
        if any(p.handwritten for p in pages):
            return None, {"doubts": ["handwriting"]}
        words = document_words(clean_pdf)
        # Embedded data and learned forms are read by code, which cannot follow the company's written instructions.
        xml = einvoice.embedded_xml(source) if source and not instructions else None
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
        new = notices(words, form.samples if form else [])
        if new:
            return None, {**info, "doubts": [f"the page says {w}" for w in new]}
        if form and not instructions and len(form.samples) >= RULES_AFTER and ly.can_read(body):
            try:
                return ly.read(dt, body, words).document, {**info, "by": "rules"}
            except ly.Declined as e:
                info["rules"] = str(e)
        agents = self.ctx.cfg.agents
        ask: dict[str, Any] = dict(task="read", system=short_system(self.ctx.cfg.tenant, dt, instructions), schema=short_schema(dt), content=short_content(dt, clean_pdf, words, msg, ly.hints(body)))
        answer = self.ctx.llm.structured(agent=agents.reader, **ask)
        doc = to_document(dt, answer, words)
        second = known.tagger.read(dt, words) if known.tagger and form and words.source != "none" else None
        gaps = left_out(dt, doc, words, form.samples if form else [])
        found = doubts(dt, doc, words, answer, body, important, second) + gaps
        info["problems"] = _remarks(answer)
        if not found:
            return doc, {**info, "by": agents.reader.model}
        info["doubts"] = found[:20]
        if agents.confirmer:
            answer = self.ctx.llm.structured(agent=agents.confirmer, **ask)
            unlike = unsettled(dt, doc, to_document(dt, answer, words), gaps)
            if not unlike:
                info["problems"] = _remarks(answer)
                return doc, {**info, "by": f"{agents.reader.model} and {agents.confirmer.model}"}
            info["differences"] = unlike[:20]
        return None, info


def _remarks(answer: dict[str, Any]) -> list[str]:
    return [str(p)[:200] for p in answer.get("problems") or []][:10]


def teaches(job: Job) -> bool:
    by = (job.meta.get("reading") or {}).get("by", "full")
    return by == "full" or bool(job.corrections) or bool(job.meta.get("approved_by"))
