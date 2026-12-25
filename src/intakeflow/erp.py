"""Clients for the systems IntakeFlow writes finished documents to and reads master data from.

Every `create` is safe to repeat: the same idempotency key never creates a second
record. Failures raise DeliveryError with the other system's own message, and say
whether trying again later could help.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .config import NetSuiteConnection, QuickBooksConnection, RestConnection, TenantConfig
from .models import get_path, is_empty

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class DeliveryError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class Created:
    id: str | None = None
    number: str | None = None
    url: str | None = None


# ------------------------------------------------------------------ record templates


def _convert(v: Any, spec: str, ctx: dict[str, Any]) -> Any:
    name, _, arg = spec.partition(":")
    if name == "lookup":  # lookup:table.column.wanted_column
        table, column, wanted = arg.split(".")
        rows = ctx["lookup"](table, column, v)
        if not rows or is_empty(rows[0].get(wanted)):
            raise ValueError(f"no {wanted} for it in the {table} table")
        return rows[0][wanted]
    if name == "number":
        return float(v)
    if name == "int":
        return int(float(v))
    if name == "str":
        return str(v)
    if name == "truncate":
        return str(v)[: int(arg)]
    if name == "date":
        return date.fromisoformat(str(v)[:10]).strftime(arg or "%Y-%m-%d")
    raise ValueError(f"unknown conversion {spec!r}")


def render_body(template: Any, ctx: dict[str, Any], line: dict[str, Any] | None = None) -> Any:
    """Fill a record template.

    "$header.po_number" is replaced by that value ("$$" for a literal dollar sign);
    conversions follow a bar: "$header.po_date|date:%m/%d/%Y", "$line.quantity|number",
    "$line.resolved.item_number|lookup:items.item_number.netsuite_id". `default:x` fills an
    empty value, and "=x|lookup:..." converts a fixed one.
    A list item with `$each: lines` is repeated per line item; one with `$if: path` is
    left out when that value is empty or zero. Empty values and the objects that only
    held them are left out, so the other system applies its defaults.
    """
    if isinstance(template, str):
        if template.startswith("$$"):
            return template[1:]
        fixed = template.startswith("=") and "|" in template
        if not template.startswith("$") and not fixed:
            return template.format(job_id=ctx.get("job_id", "")) if "{job_id}" in template else template
        path, *convs = template[1:].split("|")
        v = path if fixed else get_path(ctx, path.strip(), line)
        if is_empty(v) and convs and convs[0].strip().startswith("default:"):
            v = convs[0].strip()[8:]
        convs = [c for c in convs if not c.strip().startswith("default:")]
        if is_empty(v):
            return None
        for c in convs:
            try:
                v = _convert(v, c.strip(), ctx)
            except (TypeError, ValueError) as e:
                raise DeliveryError(f"{path} value {v!r} cannot be sent: {e}") from e
        return v
    if isinstance(template, dict):
        out = {k: render_body(v, ctx, line) for k, v in template.items() if k not in ("$each", "$if")}
        return {k: v for k, v in out.items() if v is not None} or None
    if isinstance(template, list):
        items: list[Any] = []
        for t in template:
            if isinstance(t, dict) and t.get("$if") and not get_path(ctx, t["$if"], line):
                continue
            if isinstance(t, dict) and t.get("$each"):
                items += [render_body(t, ctx, ln) for ln in get_path(ctx, t["$each"]) or []]
            else:
                items.append(render_body(t, ctx, line))
        return [i for i in items if i is not None] or None
    return template


# ------------------------------------------------------------------ http


class _Client:
    label = "server"

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(timeout=60, transport=transport)
        self._lock = threading.Lock()
        self._token: tuple[str, float] = ("", 0.0)

    def _fetch_token(self) -> tuple[str, float]:  # pragma: no cover - overridden
        raise NotImplementedError

    def token(self, stale: str | None = None) -> str:
        with self._lock:
            if self._token[0] == stale or time.time() > self._token[1] - 120:
                value, ttl = self._fetch_token()
                self._token = (value, time.time() + ttl)
            return self._token[0]

    def _send(self, method: str, url: str, **kw: Any) -> httpx.Response:
        try:
            return self.http.request(method, url, **kw)
        except httpx.HTTPError as e:
            raise DeliveryError(f"cannot reach {self.label}: {e or type(e).__name__}", retryable=True) from e

    def request(self, method: str, url: str, headers: dict[str, str] | None = None, **kw: Any) -> httpx.Response:
        tok = self.token()
        r = self._send(method, url, headers={**(headers or {}), "Authorization": f"Bearer {tok}"}, **kw)
        if r.status_code == 401:  # expired or revoked early: one fresh token, one more try
            r = self._send(method, url, headers={**(headers or {}), "Authorization": f"Bearer {self.token(tok)}"}, **kw)
        return self.check(r)

    def check(self, r: httpx.Response) -> httpx.Response:
        if r.status_code >= 400:
            raise DeliveryError(f"{self.label} refused it ({r.status_code}): {self.error_text(r)}",
                                retryable=r.status_code in RETRY_STATUS)
        return r

    def error_text(self, r: httpx.Response) -> str:
        return " ".join(r.text.split())[:400] or r.reason_phrase

    def _token_response(self, r: httpx.Response) -> dict[str, Any]:
        if r.status_code >= 400:
            raise DeliveryError(f"{self.label} sign-in failed ({r.status_code}): {self.error_text(r)}",
                                retryable=r.status_code in RETRY_STATUS)
        return r.json()


# NetSuite's own page for each transaction type.
_NETSUITE_PAGES = {"salesOrder": "salesord", "vendorBill": "vendbill", "purchaseOrder": "purchord",
                   "estimate": "estimate", "invoice": "custinvc", "itemReceipt": "itemrcpt"}


def _record_url(app: str, record_type: str, rid: str | None) -> str | None:
    page = _NETSUITE_PAGES.get(record_type)
    return f"{app}/app/accounting/transactions/{page}.nl?id={rid}" if page and rid else None


class NetSuite(_Client):
    label = "NetSuite"

    def __init__(self, cfg: NetSuiteConnection, base_dir: Path, transport: httpx.BaseTransport | None = None):
        super().__init__(transport)
        self.cfg = cfg
        self.base_dir = base_dir
        host = cfg.account_id.lower().replace("_", "-")
        self.base = (cfg.base_url or f"https://{host}.suitetalk.api.netsuite.com").rstrip("/") + "/services/rest"
        self.app = f"https://{host}.app.netsuite.com"

    def _fetch_token(self) -> tuple[str, float]:
        import jwt

        url = f"{self.base}/auth/oauth2/v1/token"
        key = self.cfg.private_key
        if not key:
            p = Path(self.cfg.private_key_path or "")
            key = (p if p.is_absolute() else self.base_dir / p).read_text()
        now = int(time.time())
        assertion = jwt.encode({"iss": self.cfg.client_id, "scope": "rest_webservices", "aud": url, "iat": now,
                                "exp": now + 1800}, key, algorithm=self.cfg.algorithm,
                               headers={"kid": self.cfg.certificate_id})
        d = self._token_response(self._send("POST", url, data={
            "grant_type": "client_credentials", "client_assertion": assertion,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"}))
        return d["access_token"], float(d.get("expires_in", 3600))

    def error_text(self, r: httpx.Response) -> str:
        try:
            d = r.json()
            parts = [e.get("detail", "") + (f" [{e['o:errorPath']}]" if e.get("o:errorPath") else "")
                     for e in d.get("o:errorDetails", [])]
            return "; ".join(p for p in parts if p)[:600] or d.get("title") or super().error_text(r)
        except (ValueError, AttributeError):
            return super().error_text(r)

    def create(self, record_type: str, body: dict[str, Any], key: str) -> Created:
        # PUT by external ID creates the record, or finds the one an earlier attempt created.
        url = f"{self.base}/record/v1/{record_type}/eid:{quote(key, safe='')}"
        r = self.request("PUT", url, json=body)
        rid = None
        m = re.search(r"/([^/]+)/?$", r.headers.get("location", ""))
        if m and not m.group(1).startswith("eid"):
            rid = m.group(1)
        number = None
        try:  # read back what NetSuite saved
            d = self.request("GET", url, params={"fields": "id,tranId"}).json()
            rid, number = str(d.get("id") or rid or "") or None, d.get("tranId")
        except (DeliveryError, ValueError):
            pass  # created all the same; only the number is unknown
        return Created(rid, number, _record_url(self.app, record_type, rid))

    def query(self, q: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        while True:
            d = self.request("POST", f"{self.base}/query/v1/suiteql", headers={"Prefer": "transient"},
                             params={"limit": 1000, "offset": len(rows)}, json={"q": q}).json()
            items = d.get("items", [])
            rows += [{k: v for k, v in i.items() if k != "links"} for i in items]
            if not items or len(rows) >= int(d.get("totalResults") or 0):
                return rows

    def test(self) -> str:
        self.query("SELECT id FROM currency")
        return "Signed in and ran a query"


class QuickBooks(_Client):
    label = "QuickBooks"

    def __init__(self, cfg: QuickBooksConnection, data_dir: Path, transport: httpx.BaseTransport | None = None):
        super().__init__(transport)
        self.cfg = cfg
        host = "https://sandbox-quickbooks.api.intuit.com" if cfg.sandbox else "https://quickbooks.api.intuit.com"
        self.base = f"{(cfg.base_url or host).rstrip('/')}/v3/company/{cfg.realm_id}"
        self.token_file = data_dir / f"quickbooks-{re.sub(r'[^0-9A-Za-z]', '', cfg.realm_id)}.json"

    def _fetch_token(self) -> tuple[str, float]:
        # Intuit replaces the refresh token about once a day; the newest one must be kept.
        saved = json.loads(self.token_file.read_text()) if self.token_file.exists() else {}
        same = saved.get("seed") == self.cfg.refresh_token
        refresh = saved["refresh_token"] if same else self.cfg.refresh_token  # a new token in the config wins
        d = self._token_response(self._send(
            "POST", self.cfg.token_url, auth=(self.cfg.client_id, self.cfg.client_secret),
            headers={"Accept": "application/json"}, data={"grant_type": "refresh_token", "refresh_token": refresh}))
        tmp = self.token_file.with_suffix(".part")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps({"seed": self.cfg.refresh_token, "refresh_token": d.get("refresh_token", refresh)}))
        tmp.replace(self.token_file)
        return d["access_token"], float(d.get("expires_in", 3600))

    def error_text(self, r: httpx.Response) -> str:
        try:
            errs = r.json()["Fault"]["Error"]
            return "; ".join(e.get("Detail") or e.get("Message") or "" for e in errs)[:600]
        except (ValueError, KeyError, TypeError):
            return super().error_text(r)

    def create(self, record_type: str, body: dict[str, Any], key: str) -> Created:
        rid = uuid.uuid5(uuid.NAMESPACE_URL, f"{self.cfg.realm_id}/{key}").hex  # same key, same request id
        r = self.request("POST", f"{self.base}/{record_type.lower()}", json=body, headers={"Accept": "application/json"},
                         params={"minorversion": self.cfg.minor_version, "requestid": rid})
        d = r.json()
        rec = d.get(record_type) or next((v for v in d.values() if isinstance(v, dict) and "Id" in v), {})
        return Created(rec.get("Id"), rec.get("DocNumber"))

    def query(self, q: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        while True:
            d = self.request("GET", f"{self.base}/query", headers={"Accept": "application/json"}, params={
                "query": f"{q} STARTPOSITION {len(rows) + 1} MAXRESULTS 1000", "minorversion": self.cfg.minor_version,
            }).json().get("QueryResponse", {})
            page = next((v for v in d.values() if isinstance(v, list)), [])
            rows += [_flatten(x) for x in page]
            if len(page) < 1000:
                return rows

    def test(self) -> str:
        rows = self.query("select * from CompanyInfo")
        return f"Signed in to {rows[0].get('CompanyName', 'the company')}" if rows else "Signed in"


class Rest(_Client):
    label = "The server"

    def __init__(self, cfg: RestConnection, transport: httpx.BaseTransport | None = None):
        super().__init__(transport)
        self.cfg = cfg
        self._csrf_token = ""
        self._csrf_lock = threading.Lock()

    def _fetch_token(self) -> tuple[str, float]:
        data = {"grant_type": "client_credentials", "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret}
        if self.cfg.scope:
            data["scope"] = self.cfg.scope
        d = self._token_response(self._send("POST", self.cfg.token_url or "", data=data))
        return d["access_token"], float(d.get("expires_in", 3600))

    def request(self, method: str, url: str, headers: dict[str, str] | None = None, **kw: Any) -> httpx.Response:
        h = {**self.cfg.headers, **(headers or {})}
        if self.cfg.token_url:
            return super().request(method, url, headers=h, **kw)
        if self.cfg.username:
            kw["auth"] = (self.cfg.username, self.cfg.password or "")
        return self.check(self._send(method, url, headers=h, **kw))

    def _csrf(self, fresh: bool = False) -> dict[str, str]:
        """The token of this session; the client keeps the cookies it belongs to."""
        if not self.cfg.csrf:
            return {}
        with self._csrf_lock:
            if fresh or not self._csrf_token:
                r = self.request("GET", self.cfg.base_url.rstrip("/") + "/", headers={"X-CSRF-Token": "Fetch", "Accept": "application/json"})
                self._csrf_token = r.headers.get("x-csrf-token", "")
            return {"X-CSRF-Token": self._csrf_token}

    def find(self, query: str) -> dict[str, Any] | None:
        """The first record a query returns: a plain list, or the envelopes of OData 2 and 4."""
        d = self.request("GET", f"{self.cfg.base_url.rstrip('/')}/{query.lstrip('/')}", headers={"Accept": "application/json"}).json()
        if isinstance(d, dict):
            d = d.get("value", d.get("d", d))
        if isinstance(d, dict):
            d = d.get("results", [])
        return d[0] if d else None

    def send(self, method: str, path: str, body: dict[str, Any], key: str) -> Any:
        url = f"{self.cfg.base_url.rstrip('/')}/{path.lstrip('/')}"
        headers = {"Idempotency-Key": key, "Accept": "application/json"}
        try:
            r = self.request(method, url, json=body, headers={**headers, **self._csrf()})
        except DeliveryError as e:
            if not (self.cfg.csrf and "(403)" in str(e)):  # the session behind the token ended: a new one, once
                raise
            r = self.request(method, url, json=body, headers={**headers, **self._csrf(fresh=True)})
        try:
            return r.json()
        except ValueError:
            return {}

    def test(self) -> str:
        r = self._send("GET", self.cfg.base_url)
        return f"Reachable (answered {r.status_code}); sign-in is checked on the first delivery"


def _flatten(d: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """{"MetaData": {"X": 1}} -> {"MetaData.X": 1}, so columns can be named in matchers."""
    out: dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out.update(_flatten(v, f"{prefix}{k}."))
        elif not isinstance(v, list):
            out[prefix + k] = v
    return out


class Connections:
    """The tenant's named connections, created on first use."""

    def __init__(self, cfg: TenantConfig, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.transport = transport
        self._made: dict[str, Any] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> Any:
        with self._lock:
            if name not in self._made:
                c = self.cfg.connections[name]
                if isinstance(c, NetSuiteConnection):
                    self._made[name] = NetSuite(c, Path(self.cfg.base_dir), self.transport)
                elif isinstance(c, QuickBooksConnection):
                    self._made[name] = QuickBooks(c, self.cfg.resolve_path(self.cfg.storage.data_dir), self.transport)
                else:
                    self._made[name] = Rest(c, self.transport)
            return self._made[name]
