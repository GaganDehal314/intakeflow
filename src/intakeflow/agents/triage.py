"""Page triage agent: for scans, faxes and multi-page files, label each page
(order content, fax cover sheet, terms & conditions, blank, unrelated) and
detect rotation, so extraction sees only upright, relevant pages."""

from __future__ import annotations

from ..llm import image_block, strict_object, text_block
from ..models import PageInfo
from .. import pdf as pdfu
from .base import AgentContext

ROLES = ["order_content", "cover_sheet", "terms_and_conditions", "blank", "other_document", "unknown"]

SYSTEM = """You prepare scanned and faxed business documents for data extraction.
For every page image, report:
- role: order_content (any page carrying document data: header, addresses, line items,
  totals, notes, shipping instructions, continuation pages); cover_sheet (fax/email cover
  pages); terms_and_conditions (boilerplate legal terms); blank; other_document (an
  unrelated document bundled in the same file); unknown.
- rotation_cw: degrees the page must be rotated CLOCKWISE to read upright (0, 90, 180, 270).
- handwritten: true if the key data is handwritten.
- legible: false only if a human could not reliably read the key data.
When unsure whether a page carries order data, use order_content."""

MAX_TRIAGE_PAGES = 40


class TriageAgent:
    name = "triage"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx
        self.schema = strict_object(
            {
                "pages": {
                    "type": "array",
                    "items": strict_object(
                        {
                            "page": {"type": "integer"},
                            "role": {"type": "string", "enum": ROLES},
                            "rotation_cw": {"type": "integer", "enum": [0, 90, 180, 270]},
                            "handwritten": {"type": "boolean"},
                            "legible": {"type": "boolean"},
                        }
                    ),
                }
            }
        )

    def needed(self, pages: list[PageInfo]) -> bool:
        mode = self.ctx.cfg.agents.triage_mode
        if mode == "never":
            return False
        if mode == "always":
            return True
        return len(pages) > 2 or any(not p.has_text_layer for p in pages)

    def run(self, data: bytes, pages: list[PageInfo]) -> list[PageInfo]:
        texts = pdfu.page_texts(data, max_pages=MAX_TRIAGE_PAGES)
        content = []
        for p in pages[:MAX_TRIAGE_PAGES]:
            content.append(text_block(f"Page {p.index + 1}. Text layer start: {texts[p.index][:200]!r}"))
            content.append(image_block(pdfu.render_page_png(data, p.index, dpi=60, max_side=800)))
        content.append(text_block(f"Label all {min(len(pages), MAX_TRIAGE_PAGES)} pages."))
        out = self.ctx.llm.structured(
            task="triage", agent=self.ctx.cfg.agents.triage, system=SYSTEM, content=content, schema=self.schema
        )
        by_page = {r["page"]: r for r in out.get("pages", [])}
        result = []
        for p in pages:
            r = by_page.get(p.index + 1)
            if r:
                p = p.model_copy(
                    update={
                        "role": r["role"],
                        "rotation": r["rotation_cw"] % 360,
                        "handwritten": r["handwritten"],
                        "legible": r["legible"],
                    }
                )
            else:
                p = p.model_copy(update={"role": "unknown"})
            result.append(p)
        return result
