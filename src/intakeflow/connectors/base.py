from __future__ import annotations

import email
import email.policy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Literal, Protocol

from ..models import Attachment, InboundMessage

Outcome = Literal["processed", "review", "ignored", "failed"]


class Connector(Protocol):
    name: str

    def fetch(self, limit: int = 50) -> list[InboundMessage]:
        """Return new messages. Must not mark them read/processed."""

    def mark(self, message_id: str, outcome: Outcome) -> None:
        """Record the outcome in the source system (move, tag, mark read)."""


def parse_eml(raw: bytes, source: str, message_id: str) -> InboundMessage:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    body = ""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is not None:
        try:
            body = part.get_content()
        except Exception:
            body = ""
    atts = []
    for p in msg.iter_attachments():
        data = p.get_payload(decode=True)
        if data:
            atts.append(
                Attachment(filename=p.get_filename() or "attachment", content_type=p.get_content_type(), data=data)
            )
    try:
        received = parsedate_to_datetime(msg["date"]) if msg["date"] else datetime.now(timezone.utc)
    except (TypeError, ValueError):
        received = datetime.now(timezone.utc)
    return InboundMessage(
        source=source,
        message_id=message_id,
        sender=str(msg["from"] or ""),
        subject=str(msg["subject"] or ""),
        body=body[:20000],
        received_at=received,
        attachments=atts,
    )
