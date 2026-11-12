"""Front (frontapp.com) shared-inbox connector.

Lists conversations in one inbox, skips those already tagged, downloads
message attachments, and tags conversations with the outcome.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from ..config import FrontSource
from ..models import Attachment, InboundMessage
from .base import Outcome


class FrontConnector:
    name = "front"

    def __init__(self, cfg: FrontSource):
        self.cfg = cfg
        self._tag_ids: dict[str, str] = {}

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.cfg.base_url,
            headers={"Authorization": f"Bearer {self.cfg.api_token}", "Accept": "application/json"},
            timeout=60,
            follow_redirects=True,
        )

    def fetch(self, limit: int = 50) -> list[InboundMessage]:
        skip = {t for t in (self.cfg.processed_tag, self.cfg.review_tag) if t}
        out: list[InboundMessage] = []
        with self._client() as c:
            r = c.get(f"/inboxes/{self.cfg.inbox_id}/conversations", params={"limit": min(limit, 100)})
            r.raise_for_status()
            for conv in r.json().get("_results", []):
                if skip & {t.get("name") for t in conv.get("tags", [])}:
                    continue
                mr = c.get(f"/conversations/{conv['id']}/messages")
                mr.raise_for_status()
                for m in mr.json().get("_results", []):
                    if not m.get("is_inbound", True):
                        continue
                    atts = []
                    for a in m.get("attachments", []):
                        url = a.get("url")
                        if not url:
                            continue
                        dr = c.get(url)
                        dr.raise_for_status()
                        atts.append(
                            Attachment(
                                filename=a.get("filename") or "attachment",
                                content_type=a.get("content_type") or "",
                                data=dr.content,
                            )
                        )
                    if not atts:
                        continue
                    author = (m.get("recipients") or [{}])[0]
                    out.append(
                        InboundMessage(
                            source="front",
                            # conversation id is what we tag; message id keeps it unique
                            message_id=f"{conv['id']}:{m['id']}",
                            sender=author.get("handle", ""),
                            subject=m.get("subject") or conv.get("subject") or "",
                            body=(m.get("text") or m.get("body") or "")[:20000],
                            received_at=datetime.fromtimestamp(m.get("created_at", 0), tz=timezone.utc),
                            attachments=atts,
                        )
                    )
        return out[:limit]

    def _tag_id(self, c: httpx.Client, name: str) -> str:
        if name not in self._tag_ids:
            r = c.get("/tags")
            r.raise_for_status()
            for t in r.json().get("_results", []):
                self._tag_ids[t["name"]] = t["id"]
            if name not in self._tag_ids:
                r = c.post("/tags", json={"name": name})
                r.raise_for_status()
                self._tag_ids[name] = r.json()["id"]
        return self._tag_ids[name]

    def mark(self, message_id: str, outcome: Outcome) -> None:
        tag = self.cfg.review_tag if outcome in ("review", "failed") else self.cfg.processed_tag
        if not tag:
            return
        conv_id = message_id.split(":", 1)[0]
        with self._client() as c:
            c.post(f"/conversations/{conv_id}/tags", json={"tag_ids": [self._tag_id(c, tag)]}).raise_for_status()
