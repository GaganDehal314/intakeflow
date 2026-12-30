"""Page triage agent: for scans, faxes and multi-page files, label each page
(content, fax cover sheet, terms & conditions, blank, unrelated), detect
rotation, and find where one document ends and the next begins, so extraction
sees only the upright pages of a single document."""

from __future__ import annotations

from .. import pdf as pdfu
from ..instructions import COMPANY
from ..llm import image_block, strict_object, text_block
from ..models import InboundMessage, PageInfo
from .base import AgentContext

ROLES = ["order_content", "cover_sheet", "terms_and_conditions", "blank", "other_document", "unknown"]

SYSTEM = """You prepare scanned, faxed and multi-page business documents for data extraction.
For every page image, report:
- role: order_content (any page carrying document data: header, addresses, line items,
  totals, notes, shipping instructions, continuation pages); cover_sheet (fax/email cover
  pages); terms_and_conditions (boilerplate legal terms); blank; other_document (a page of a
  document we do not process); unknown.
- rotation_cw: degrees the page must be rotated CLOCKWISE to read upright (0, 90, 180, 270).
- handwritten: true if the key data is handwritten.
- legible: false only if a human could not reliably read the key data.
When unsure whether a page carries document data, use order_content."""

SPLIT = """

One file can hold several separate documents (a batch of invoices, a shipping packet).
For every page also report:
- document_type: the type of the document this page belongs to, or none:
{types}
- starts_document: true on the first page of each separate document, false on its
  continuation pages. A new document has its own document number or its own heading;
  a page that continues the same line-item table, repeats the same document number, or
  says "page 2 of 3" is a continuation. When unsure, use false.
A document that merely mentions another (an invoice quoting a PO number) is only its own type."""

BATCH = 20  # pages per model call


class TriageAgent:
    name = "triage"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx
        self.split = ctx.cfg.agents.split_documents
        page = {
            "page": {"type": "integer"},
            "role": {"type": "string", "enum": ROLES},
            "rotation_cw": {"type": "integer", "enum": [0, 90, 180, 270]},
            "handwritten": {"type": "boolean"},
            "legible": {"type": "boolean"},
        }
        self.system = SYSTEM
        if self.split:
            page["document_type"] = {"type": "string", "enum": [d.name for d in ctx.cfg.document_types] + ["none"]}
            page["starts_document"] = {"type": "boolean"}
            self.system += SPLIT.format(types="\n".join(f"  - {d.name}: {d.description.strip()}" for d in ctx.cfg.document_types))
        self.schema = strict_object({"pages": {"type": "array", "items": strict_object(page)}})

    def needed(self, pages: list[PageInfo]) -> bool:
        mode = self.ctx.cfg.agents.triage_mode
        if mode != "auto":
            return mode == "always"
        return len(pages) > (1 if self.split else 2) or any(not p.has_text_layer for p in pages)

    def run(self, data: bytes, pages: list[PageInfo], msg: InboundMessage | None = None) -> list[PageInfo]:
        texts = pdfu.page_texts(data, max_pages=len(pages))
        result: list[PageInfo] = []
        system = self.system + self.ctx.instructions().prompt(self.ctx.cfg.tenant, only=COMPANY)
        for start in range(0, len(pages), BATCH):
            batch = pages[start:start + BATCH]
            content = []
            if msg is not None:
                content.append(text_block(f"Covering email, for context only:\nFrom: {msg.sender}\nSubject: {msg.subject}\n{msg.body[:1000]}"))
            if result:
                last = result[-1]
                content.append(text_block(f"The file has {len(pages)} pages. Page {last.index + 1}, just before these, was "
                                          f"{last.role}, document_type {last.document_type}. Its text started: {texts[last.index][:300]!r}"))
            for p in batch:
                content.append(text_block(f"Page {p.index + 1}. Text layer start: {texts[p.index][:300]!r}"))
                content.append(image_block(pdfu.render_page_png(data, p.index, dpi=60, max_side=800)))
            content.append(text_block(f"Label all {len(batch)} pages ({batch[0].index + 1} to {batch[-1].index + 1})."))
            out = self.ctx.llm.structured(
                task="triage", agent=self.ctx.cfg.agents.triage, system=system, content=content, schema=self.schema
            )
            by_page = {r["page"]: r for r in out.get("pages", [])}
            for p in batch:
                r = by_page.get(p.index + 1)
                result.append(p.model_copy(update={"role": "unknown"} if not r else {
                    "role": r["role"], "rotation": r["rotation_cw"] % 360, "handwritten": r["handwritten"],
                    "legible": r["legible"], "document_type": r.get("document_type"),
                    "starts_document": bool(r.get("starts_document")),
                }))
        return result


def split_pages(pages: list[PageInfo]) -> list[tuple[str | None, list[PageInfo]]]:
    """Group triaged pages into documents: (document type or None, its pages).

    A new group starts where triage says a document starts, or where the type
    changes. Cover sheets and blank pages before the first document join it, so
    reviewers still see them; pages of other documents are left out.
    """
    groups: list[tuple[str | None, list[PageInfo]]] = []
    waiting: list[PageInfo] = []
    for p in pages:
        if p.role in ("cover_sheet", "blank", "terms_and_conditions"):
            (groups[-1][1] if groups else waiting).append(p)
            continue
        if p.role == "other_document" or p.document_type == "none":
            t = None
        else:
            t = p.document_type
        # An unrelated page in the middle (a drawing, a logo page) does not end a document.
        prev = next((g for g in reversed(groups) if g[0] is not None), None) if t is not None else (groups[-1] if groups else None)
        if prev is not None and prev[0] == t and not (p.starts_document and t is not None):
            prev[1].append(p)
        else:
            groups.append((t, waiting + [p]))
            waiting = []
    if waiting:
        groups.append((None, waiting))
    return groups
