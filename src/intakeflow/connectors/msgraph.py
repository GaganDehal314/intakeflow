"""Microsoft 365 / Outlook connector via Microsoft Graph.

Uses app-only (client credentials) auth. The client's admin registers an app
with the `Mail.ReadWrite` application permission and should restrict it to the
orders mailbox with an Exchange application access policy (see docs/DEPLOYMENT.md).
"""

from __future__ import annotations

import base64
import time
from datetime import datetime

import httpx

from ..config import GraphSource
from ..models import Attachment, InboundMessage
from .base import Outcome

GRAPH = "https://graph.microsoft.com/v1.0"


class GraphConnector:
    name = "msgraph"

    def __init__(self, cfg: GraphSource):
        self.cfg = cfg
        self._token: str | None = None
        self._token_exp = 0.0
        self._folder_ids: dict[str, str] = {}

    def _auth(self) -> dict[str, str]:
        if not self._token or time.time() > self._token_exp - 120:
            import msal

            app = msal.ConfidentialClientApplication(
                self.cfg.client_id,
                authority=f"https://login.microsoftonline.com/{self.cfg.tenant_id}",
                client_credential=self.cfg.client_secret,
            )
            res = app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
            if "access_token" not in res:
                raise RuntimeError(f"Graph auth failed: {res.get('error_description') or res}")
            self._token = res["access_token"]
            self._token_exp = time.time() + int(res.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=GRAPH, headers=self._auth(), timeout=60)

    def _folder_id(self, c: httpx.Client, name: str) -> str:
        if name.lower() in ("inbox", "archive", "junkemail", "deleteditems"):
            return name.lower()
        if name not in self._folder_ids:
            r = c.get(
                f"/users/{self.cfg.mailbox}/mailFolders",
                params={"$filter": f"displayName eq '{name}'", "includeHiddenFolders": "true"},
            )
            r.raise_for_status()
            vals = r.json().get("value", [])
            if vals:
                self._folder_ids[name] = vals[0]["id"]
            else:  # create it under the mailbox root
                r = c.post(f"/users/{self.cfg.mailbox}/mailFolders", json={"displayName": name})
                r.raise_for_status()
                self._folder_ids[name] = r.json()["id"]
        return self._folder_ids[name]

    def fetch(self, limit: int = 50) -> list[InboundMessage]:
        out = []
        with self._client() as c:
            folder = self._folder_id(c, self.cfg.folder)
            flt = "hasAttachments eq true"
            if self.cfg.only_unread:
                flt += " and isRead eq false"
            r = c.get(
                f"/users/{self.cfg.mailbox}/mailFolders/{folder}/messages",
                params={
                    "$filter": flt,
                    "$top": str(limit),
                    "$select": "id,subject,from,receivedDateTime,body,hasAttachments",
                },
            )
            r.raise_for_status()
            for m in r.json().get("value", []):
                ar = c.get(f"/users/{self.cfg.mailbox}/messages/{m['id']}/attachments")
                ar.raise_for_status()
                atts = [
                    Attachment(
                        filename=a.get("name") or "attachment",
                        content_type=a.get("contentType") or "",
                        data=base64.b64decode(a["contentBytes"]),
                    )
                    for a in ar.json().get("value", [])
                    if a.get("@odata.type") == "#microsoft.graph.fileAttachment" and a.get("contentBytes")
                ]
                out.append(
                    InboundMessage(
                        source="msgraph",
                        message_id=m["id"],
                        sender=(m.get("from") or {}).get("emailAddress", {}).get("address", ""),
                        subject=m.get("subject") or "",
                        body=((m.get("body") or {}).get("content") or "")[:20000],
                        received_at=datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")),
                        attachments=atts,
                    )
                )
        return out

    def mark(self, message_id: str, outcome: Outcome) -> None:
        target = self.cfg.review_folder if outcome in ("review", "failed") else self.cfg.processed_folder
        with self._client() as c:
            c.patch(f"/users/{self.cfg.mailbox}/messages/{message_id}", json={"isRead": True}).raise_for_status()
            if target:
                fid = self._folder_id(c, target)
                c.post(
                    f"/users/{self.cfg.mailbox}/messages/{message_id}/move", json={"destinationId": fid}
                ).raise_for_status()
