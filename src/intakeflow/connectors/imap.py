"""Generic IMAP connector (Gmail, Google Workspace, most hosted mail).
For Microsoft 365 prefer the Graph connector (basic-auth IMAP is disabled there)."""

from __future__ import annotations

import imaplib

from ..config import ImapSource
from ..models import InboundMessage
from .base import Outcome, parse_eml


class ImapConnector:
    name = "imap"

    def __init__(self, cfg: ImapSource):
        self.cfg = cfg

    def _conn(self) -> imaplib.IMAP4_SSL:
        c = imaplib.IMAP4_SSL(self.cfg.host, self.cfg.port)
        c.login(self.cfg.username, self.cfg.password)
        c.select(self._q(self.cfg.folder))
        return c

    @staticmethod
    def _q(folder: str) -> str:
        return f'"{folder}"'

    def fetch(self, limit: int = 50) -> list[InboundMessage]:
        c = self._conn()
        try:
            typ, data = c.uid("SEARCH", None, self.cfg.search)
            uids = (data[0] or b"").split()[:limit]
            out = []
            for uid in uids:
                # BODY.PEEK keeps the message unread until we mark it.
                typ, msg_data = c.uid("FETCH", uid, "(BODY.PEEK[])")
                raw = next((part[1] for part in msg_data if isinstance(part, tuple)), None)
                if raw:
                    out.append(parse_eml(raw, "imap", uid.decode()))
            return out
        finally:
            c.logout()

    def mark(self, message_id: str, outcome: Outcome) -> None:
        target = self.cfg.review_folder if outcome in ("review", "failed") else self.cfg.processed_folder
        c = self._conn()
        try:
            c.uid("STORE", message_id, "+FLAGS", "(\\Seen)")
            if target:
                typ, _ = c.uid("MOVE", message_id, self._q(target))
                if typ != "OK":  # servers without MOVE
                    c.uid("COPY", message_id, self._q(target))
                    c.uid("STORE", message_id, "+FLAGS", "(\\Deleted)")
                    c.expunge()
        finally:
            c.logout()
