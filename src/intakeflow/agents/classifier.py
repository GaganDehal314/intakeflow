"""Classifier agent: which emails/attachments are documents we should process?

Order inboxes also receive quote requests, order-status questions, invoices,
remittances, signatures with logo images, etc. This agent decides, per
attachment, whether it is one of the tenant's configured document types.
"""

from __future__ import annotations

from .. import pdf as pdfu
from ..instructions import COMPANY
from ..llm import image_block, strict_object, text_block
from ..models import Attachment, InboundMessage
from .base import AgentContext

SYSTEM = """You triage an inbound business mailbox for {tenant}.
Decide, for each attachment, whether it is one of these document types:

{types}

Rules:
- Judge each attachment on its own content; the email text is supporting context.
- A document that merely mentions a purchase order (an invoice, packing slip, quote,
  order acknowledgement, statement, remittance) is NOT a purchase order unless it is one.
- Logos, signature images, and blank pages are never documents.
- If unsure, set is_target to true with a lower confidence: a human reviews unsure
  cases, while a missed order is costly.
"""


class ClassifierAgent:
    name = "classifier"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx
        types = "\n".join(
            f"- {d.name}: {d.description}" + (f" (often contains: {', '.join(d.classification_hints)})" if d.classification_hints else "")
            for d in ctx.cfg.document_types
        )
        self.system = SYSTEM.format(tenant=ctx.cfg.tenant, types=types)
        type_names = [d.name for d in ctx.cfg.document_types] + ["none"]
        self.schema = strict_object(
            {
                "attachments": {
                    "type": "array",
                    "items": strict_object(
                        {
                            "index": {"type": "integer"},
                            "is_target": {"type": "boolean"},
                            "document_type": {"type": "string", "enum": type_names},
                            "confidence": {"type": "number"},
                            "reason": {"type": "string"},
                        }
                    ),
                },
                "email_summary": {"type": "string"},
            }
        )

    def run(self, msg: InboundMessage, attachments: list[Attachment], pdfs: list[bytes]) -> list[dict]:
        content = [
            text_block(
                f"From: {msg.sender}\nSubject: {msg.subject}\nReceived: {msg.received_at.isoformat()}\n\n"
                f"Body (truncated):\n{msg.body[:3000]}"
            )
        ]
        for i, (att, data) in enumerate(zip(attachments, pdfs)):
            texts = pdfu.page_texts(data, max_pages=2)
            snippet = "\n".join(texts)[:2000]
            n = pdfu.page_count(data)
            content.append(text_block(f"\n--- Attachment {i}: {att.filename} ({n} pages) ---\nText layer:\n{snippet or '(none - scanned image)'}"))
            if len(snippet.strip()) < pdfu.TEXT_LAYER_MIN_CHARS:
                content.append(image_block(pdfu.render_page_png(data, 0, dpi=60, max_side=900)))
        content.append(text_block(f"\nClassify all {len(attachments)} attachments (indexes 0..{len(attachments) - 1})."))
        out = self.ctx.llm.structured(
            task="classify", agent=self.ctx.cfg.agents.classifier, system=self.system + self.ctx.instructions().prompt(self.ctx.cfg.tenant, only=COMPANY),
            content=content, schema=self.schema
        )
        by_index = {a["index"]: a for a in out.get("attachments", [])}
        return [
            by_index.get(i, {"index": i, "is_target": True, "document_type": self.ctx.cfg.document_types[0].name,
                             "confidence": 0.0, "reason": "classifier returned no decision"})
            for i in range(len(attachments))
        ]
