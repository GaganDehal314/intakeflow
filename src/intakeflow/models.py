"""Runtime data structures passed between agents."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def utcnow() -> datetime:
    return datetime.now(UTC)


class Attachment(BaseModel):
    filename: str
    content_type: str
    data: bytes = Field(repr=False)

    @classmethod
    def from_path(cls, path: Path) -> Attachment:
        from .pdf import guess_type

        return cls(filename=path.name, content_type=guess_type(path.name), data=path.read_bytes())

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


class InboundMessage(BaseModel):
    """One email/conversation (or a dropped file) from any connector."""

    source: str  # connector type
    message_id: str  # connector-native id, used to mark processed
    sender: str = ""
    subject: str = ""
    body: str = ""
    received_at: datetime = Field(default_factory=utcnow)
    attachments: list[Attachment] = Field(default_factory=list)


class FieldValue(BaseModel):
    value: Any = None
    confidence: float = 0.0
    page: int | None = None
    evidence: str | None = None


class Flag(BaseModel):
    code: str  # e.g. price_mismatch, unknown_item, low_confidence
    severity: Literal["error", "warning", "info"]
    message: str
    field: str | None = None  # document path, e.g. lines[3].unit_price
    agent: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class PageInfo(BaseModel):
    index: int  # 0-based
    role: str = "order_content"
    rotation: int = 0
    has_text_layer: bool = True
    handwritten: bool = False
    legible: bool = True
    document_type: str | None = None  # set by triage when a file may hold several documents
    starts_document: bool = False


class ExtractedDocument(BaseModel):
    document_type: str
    header: dict[str, FieldValue] = Field(default_factory=dict)
    lines: list[dict[str, FieldValue]] = Field(default_factory=list)
    # Values resolved against ERP reference data
    resolved: dict[str, Any] = Field(default_factory=dict)
    line_resolved: list[dict[str, Any]] = Field(default_factory=list)
    match_details: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""

    def to_plain(self) -> dict[str, Any]:
        """Flatten FieldValues to plain values: the view rules and exports use."""
        return {
            "header": {k: v.value for k, v in self.header.items()},
            "lines": [
                {**{k: v.value for k, v in ln.items()}, "resolved": self.line_resolved[i] if i < len(self.line_resolved) else {}}
                for i, ln in enumerate(self.lines)
            ],
            "resolved": dict(self.resolved),
        }


JobStatus = Literal[
    "received",
    "ignored",
    "processing",
    "needs_review",
    "delivery_failed",  # approved, but at least one destination refused or could not be reached
    "exported",
    "rejected",
    "failed",
]


class Delivery(BaseModel):
    """What happened when a finished document was sent to one destination."""

    destination: str  # label shown to people, e.g. "NetSuite salesOrder"
    type: str
    status: Literal["pending", "delivered", "failed"] = "pending"
    # The record the client's system created, when it reports one.
    external_id: str | None = None
    external_number: str | None = None
    url: str | None = None
    location: str | None = None  # file path or endpoint
    message: str | None = None  # error text from the client's system
    retryable: bool = False  # a temporary failure, retried automatically
    attempts: int = 0
    posted: bool = False  # the record was sent at least once, so it may exist even when no answer came
    at: datetime | None = None


class Feedback(BaseModel):
    """What a person said about a reading, and what came of it."""

    id: str = Field(default_factory=new_id)
    text: str
    field: str | None = None  # document path the point is about; None: the whole document
    by: str = ""
    at: datetime = Field(default_factory=utcnow)
    status: Literal["waiting", "done", "failed"] = "waiting"
    followed: bool | None = None  # as the model reports it; `changes` is what code found
    answer: str | None = None
    changes: list[dict[str, Any]] = Field(default_factory=list)  # {"field", "before", "after"} of the whole new reading
    error: str | None = None
    rule: dict[str, Any] | None = None  # the instruction file and version it was kept in


class Job(BaseModel):
    id: str = Field(default_factory=new_id)
    tenant: str
    source: str
    message_id: str
    sender: str = ""
    subject: str = ""
    attachment_name: str = ""
    sha256: str = ""
    status: JobStatus = "received"
    document_type: str | None = None
    classification: dict[str, Any] = Field(default_factory=dict)
    pages: list[PageInfo] = Field(default_factory=list)
    document: ExtractedDocument | None = None
    flags: list[Flag] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    deliveries: list[Delivery] = Field(default_factory=list)
    # Documents that arrived together (one email, or one file split into several) share a packet id.
    packet_id: str = ""
    # Reviewer-chosen ERP records: matcher path -> {"table": ..., "row": {...}}
    overrides: dict[str, Any] = Field(default_factory=dict)
    # Values as first extracted, kept so corrections can be measured.
    original: ExtractedDocument | None = None
    corrections: list[str] = Field(default_factory=list)  # field paths a reviewer changed
    feedback: list[Feedback] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    meta: dict[str, Any] = Field(default_factory=dict)

    def end_reread(self, error: str) -> None:
        """A new reading did not happen: the document goes back to where it was, with its values."""
        self.status = self.meta.pop("before_reread", None) or "needs_review"
        for f in self.feedback:
            if f.status == "waiting":
                f.status, f.error = "failed", error

    @property
    def has_errors(self) -> bool:
        return any(f.severity == "error" for f in self.flags)

    @property
    def has_warnings(self) -> bool:
        return any(f.severity == "warning" for f in self.flags)


# --------------------------------------------------------------------------
# Path helpers: "header.po_number", "header.ship_to.postal_code",
# "line.quantity", "resolved.customer_id", "line.resolved.item_number",
# "meta.sender", "job.id"
# --------------------------------------------------------------------------

_MISSING = object()


def _dig(obj: Any, parts: list[str]) -> Any:
    for p in parts:
        if obj is None:
            return None
        if isinstance(obj, dict):
            obj = obj.get(p)
        else:
            obj = getattr(obj, p, None)
    return obj


def get_path(ctx: dict[str, Any], path: str, line: dict[str, Any] | None = None) -> Any:
    """Resolve a dotted path against a plain context.

    ctx = {"header": {...}, "lines": [...], "resolved": {...}, "meta": {...}, "job": {...}}
    `line.*` paths resolve against `line` (the current line item).
    """
    if path.startswith("="):
        return path[1:]
    parts = path.split(".")
    if parts[0] == "line":
        return _dig(line or {}, parts[1:])
    return _dig(ctx, parts)


def is_empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, dict)) and not v)
