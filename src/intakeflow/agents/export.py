"""Export agent: renders the ERP import file and delivers it.

Layouts:
- line_per_row:  one row per line item, header values repeated (most common
                 for ERP flat-file sales-order imports).
- header_detail: an H record followed by L records (record type in column 1).
- header_only:   one row per document (e.g. invoice headers, AP vouchers).

The file can be CSV, Excel or JSON. Destinations are folders, SFTP and webhooks
(which receive the file) or an ERP API (which receives a record built from the
destination's `body` template and answers with the new record's number).

Files are written atomically (temp name then rename) so an ERP folder watcher
never picks up a half-written file. A `.flags.json` sidecar carries the review
flags for audit or for ERPs that can attach notes on import.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import string
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..config import Destination, OutputColumn, OutputConfig
from ..erp import DeliveryError, render_body
from ..models import Delivery, Flag, Job, get_path, is_empty, utcnow
from .base import AgentContext


def _format_value(col: OutputColumn, v: Any) -> str:
    if is_empty(v):
        v = col.value
    if is_empty(v):
        return ""
    if isinstance(v, dict):  # address objects: flatten
        v = ", ".join(str(x) for x in v.values() if x)
    if col.map is not None:
        v = col.map.get(str(v), col.map.get("*", v))
    if col.format:
        d = None
        if isinstance(v, (date, datetime)):
            d = v
        elif isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}", v):
            try:
                d = date.fromisoformat(v[:10])
            except ValueError:
                d = None
        if d is not None and "%" in col.format:
            v = d.strftime(col.format)
        else:
            try:
                v = format(float(v), col.format)
            except (TypeError, ValueError):
                pass
    s = str(v)
    for t in col.transform:
        name, _, arg = t.partition(":")
        if name == "upper":
            s = s.upper()
        elif name == "lower":
            s = s.lower()
        elif name == "strip":
            s = s.strip()
        elif name == "digits":
            s = re.sub(r"\D", "", s)
        elif name == "truncate":
            s = s[: int(arg)]
        elif name == "zfill":
            s = s.zfill(int(arg))
        elif name == "oneline":
            s = re.sub(r"\s+", " ", s).strip()
    return s


class _PathFormatter(string.Formatter):
    def __init__(self, ctx: dict):
        self.ctx = ctx

    def get_field(self, field_name: str, args: Any, kwargs: Any) -> tuple[Any, str]:
        v = get_path(self.ctx, field_name)
        return ("" if v is None else v), field_name


def _safe_filename(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_") or "document"


class ExportAgent:
    name = "exporter"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx

    def context(self, job: Job) -> dict[str, Any]:
        assert job.document is not None
        from ..orchestrator import job_meta

        c = job.document.to_plain()
        by_line: dict[str, list[Flag]] = {}
        for f in job.flags:
            if f.severity != "info":
                by_line.setdefault((f.field or "").partition(".")[0], []).append(f)
        for i, ln in enumerate(c["lines"]):
            ln["line_no"] = i + 1
            here = by_line.get(f"lines[{i}]", [])
            ln["flags"] = {"codes": ";".join(sorted({f.code for f in here})), "messages": "; ".join(f.message for f in here)}
        c["meta"] = job_meta(job)
        c["flags"] = {
            "count": len(job.flags),
            "errors": sum(f.severity == "error" for f in job.flags),
            "codes": ";".join(sorted({f.code for f in job.flags if f.severity != "info"})),
        }
        c["job"] = {"id": job.id, "created": job.created_at.strftime("%Y%m%d%H%M%S")}
        c["document_type"] = job.document_type
        c["job_id"] = job.id
        return c

    def rows(self, job: Job, out: OutputConfig) -> list[list[str]]:
        ctx = self.context(job)
        lines = ctx["lines"] or [{}]
        rows: list[list[str]] = []

        def render(cols: list[OutputColumn], line: dict | None) -> list[str]:
            return [_format_value(c, get_path(ctx, c.source, line) if c.source else None) for c in cols]

        if out.layout == "line_per_row":
            for ln in lines:
                rows.append(render(out.columns, ln))
        elif out.layout == "header_only":
            rows.append(render(out.columns, None))
        else:  # header_detail
            h_cols = [c for c in out.columns if not c.record_types or out.header_record_type in c.record_types]
            l_cols = [c for c in out.columns if not c.record_types or out.line_record_type in c.record_types]
            rows.append([out.header_record_type] + render(h_cols, None))
            for ln in lines:
                rows.append([out.line_record_type] + render(l_cols, ln))
        return rows

    def table(self, job: Job, out: OutputConfig) -> tuple[list[str] | None, list[list[str]]]:
        rows = self.ctx.transform("before_export", self.rows(job, out), job, self.ctx.cfg)
        if out.escape_formulas:
            rows = [[_escape_formula(v) for v in r] for r in rows]
        head = [c.name for c in out.columns] if out.include_header_row and out.layout != "header_detail" else None
        return head, rows

    def render_csv(self, job: Job, out: OutputConfig) -> str:
        head, rows = self.table(job, out)
        buf = io.StringIO()
        w = csv.writer(
            buf,
            delimiter=out.delimiter,
            lineterminator="\r\n" if out.line_terminator == "crlf" else "\n",
            quoting=csv.QUOTE_ALL if out.quote_all else csv.QUOTE_MINIMAL,
        )
        if head:
            w.writerow(head)
        w.writerows(rows)
        return buf.getvalue()

    def render_json(self, job: Job, out: OutputConfig) -> str:
        if out.columns:
            names = [c.name for c in out.columns]
            data: Any = [dict(zip(names, r)) for r in self.table(job, out.model_copy(update={"layout": "line_per_row"}))[1]]
        else:
            c = self.context(job)
            data = {"job_id": job.id, "document_type": job.document_type, "header": c["header"], "lines": c["lines"],
                    "resolved": c["resolved"], "source": {"file": job.attachment_name, "sender": job.sender, "subject": job.subject}}
        return json.dumps(data, indent=2, default=str, ensure_ascii=False)

    def render_xlsx(self, job: Job, out: OutputConfig) -> bytes:
        import openpyxl

        head, rows = self.table(job, out)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = (job.document_type or "document")[:31]
        for r in ([head] if head else []) + rows:
            ws.append([None] * len(r))
            for cell, v in zip(ws[ws.max_row], r):
                v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
                if re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", v):
                    cell.value = float(v) if "." in v else int(v)
                else:
                    cell.value = v
                    cell.data_type = "s"  # text stays text: never a formula
        if head:
            ws.freeze_panes = "A2"
            for cell in ws[1]:
                cell.font = openpyxl.styles.Font(bold=True)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def render(self, job: Job) -> tuple[bytes, str]:
        """The finished file and its media type."""
        out = self.ctx.cfg.outputs[job.document_type or ""]
        if out.format == "xlsx":
            return self.render_xlsx(job, out), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if out.format == "json":
            return self.render_json(job, out).encode(), "application/json"
        return self.render_csv(job, out).encode(out.encoding, errors="replace"), "text/csv"

    def filename(self, job: Job, out: OutputConfig) -> str:
        name = _PathFormatter(self.context(job)).format(out.filename)
        stem, ext = os.path.splitext(name)
        if out.format != "csv":  # the template's .csv default should not mislabel other formats
            ext = f".{out.format}"
        return _safe_filename(stem)[:180] + (ext or ".csv")

    def label(self, d: Destination) -> str:
        if d.name:
            return d.name
        if d.type in ("netsuite", "quickbooks"):
            return f"{'NetSuite' if d.type == 'netsuite' else 'QuickBooks'} {d.record_type}"
        return {"folder": "Import folder", "sftp": f"SFTP {d.host}", "webhook": "Webhook", "rest": d.connection or "API"}[d.type]

    def run(self, job: Job) -> list[Delivery]:
        """Send the document everywhere it has not been delivered yet."""
        out = self.ctx.cfg.outputs[job.document_type or ""]
        before = job.deliveries if len(job.deliveries) == len(out.destinations) else []
        result: list[Delivery] = []
        for i, d in enumerate(out.destinations):
            rec = before[i].model_copy() if before else Delivery(destination=self.label(d), type=d.type)
            if rec.status == "delivered":
                result.append(rec)
                continue
            rec.attempts += 1
            rec.at = utcnow()
            rec.message, rec.retryable = None, False
            try:
                self._deliver(d, out, job, rec)
                rec.status = "delivered"
            except DeliveryError as e:
                rec.status, rec.message, rec.retryable = "failed", str(e), e.retryable
            except OSError as e:  # share offline, SFTP refused, disk full: worth another try
                rec.status, rec.message, rec.retryable = "failed", f"{type(e).__name__}: {e}", True
            except Exception as e:
                rec.status, rec.message = "failed", f"{type(e).__name__}: {e}"
            result.append(rec)
        return result

    # ------------------------------------------------------------------ delivery

    def _deliver(self, d: Destination, out: OutputConfig, job: Job, rec: Delivery) -> None:
        if d.type in ("rest", "netsuite", "quickbooks"):
            self._create_record(d, job, rec)
            return
        fname = self.filename(job, out)
        data, media_type = self.render(job)
        flags = json.dumps({"job_id": job.id, "status": job.status, "source_file": job.attachment_name,
                            "flags": [f.model_dump() for f in job.flags]}, indent=2, default=str).encode()
        sidecar = fname.rsplit(".", 1)[0] + ".flags.json"
        with_flags = out.write_flags_sidecar and bool(job.flags)
        if d.type == "folder":
            root = self.ctx.cfg.resolve_path(d.path or "out")
            root.mkdir(parents=True, exist_ok=True)
            if with_flags:  # first, so the flags are there when the ERP picks the file up
                self._atomic_write(root, sidecar, flags, out.atomic_writes)
            self._atomic_write(root, fname, data, out.atomic_writes)
            rec.location = str(root / fname)
        elif d.type == "sftp":
            self._sftp(d, [(sidecar, flags)] * with_flags + [(fname, data)])
            rec.location = f"sftp://{d.host}/{(d.path or '').strip('/')}/{fname}"
        else:
            import httpx

            body = {"job_id": job.id, "filename": fname, "document_type": job.document_type, "media_type": media_type,
                    "document": self.context(job), "flags": json.loads(flags)["flags"]}
            body["csv" if out.format == "csv" else "content_base64"] = (
                data.decode(out.encoding) if out.format == "csv" else base64.b64encode(data).decode())
            if d.include_file:
                original = self.ctx.load_file(job.sha256)
                body["original_pdf_base64"] = base64.b64encode(original).decode() if original else None
            try:
                r = httpx.post(
                    d.url or "", timeout=60, content=json.dumps(body, default=str).encode(),
                    headers={"Content-Type": "application/json",
                             "Idempotency-Key": d.idempotency_key.format(job_id=job.id), **d.headers})
            except httpx.HTTPError as e:
                raise DeliveryError(f"cannot reach the webhook: {e or type(e).__name__}", retryable=True) from e
            if r.status_code >= 400:
                raise DeliveryError(f"the webhook answered {r.status_code}: {r.text[:300]}",
                                    retryable=r.status_code in (408, 429) or r.status_code >= 500)
            rec.location = f"{d.url}#{fname}"

    def _create_record(self, d: Destination, job: Job, rec: Delivery) -> None:
        client = self.ctx.connections.get(d.connection)
        ctx = self.context(job)
        body = render_body(d.body, {**ctx, "lookup": self.ctx.refs.lookup}) or {}
        body = self.ctx.transform("before_create", body, job, self.ctx.cfg)
        key = d.idempotency_key.format(job_id=job.id)
        if d.type == "rest":
            answer = self._already_there(d, client, ctx, rec)
            if answer is None:
                rec.posted = True
                answer = client.send(d.method, d.url or "", body, key)
            dig = lambda p: get_path(answer, p) if p and isinstance(answer, dict) else None  # noqa: E731
            text = lambda v: None if v is None else str(v)  # noqa: E731
            rec.external_id, rec.external_number = text(dig(d.result_id)), text(dig(d.result_number))
            rec.url = text(dig(d.result_url))
        else:
            made = client.create(d.record_type, body, key)
            rec.external_id, rec.external_number, rec.url = made.id, made.number, made.url
        rec.location = d.connection

    def _already_there(self, d: Destination, client: Any, ctx: dict[str, Any], rec: Delivery) -> dict[str, Any] | None:
        if not d.find:
            return None
        quoted = re.sub(r"\{([^{}]+)\}", lambda m: quote(str(get_path(ctx, m[1]) or "").replace("'", "''"), safe=""), d.find)
        found = client.find(quoted)
        if found is None:
            return None
        if rec.posted:  # an earlier try got through, only its answer was lost
            prefix = (d.result_id or "").rpartition(".")[0]
            for part in reversed(prefix.split(".") if prefix else []):
                found = {part: found}
            return found
        number = get_path(found, (d.result_number or d.result_id or "").rpartition(".")[2]) or ""
        raise DeliveryError(f"{self.label(d)} already has this order{f' as {number}' if number else ''}. Nothing was sent")

    @staticmethod
    def _sftp(d: Destination, files: list[tuple[str, bytes]]) -> None:
        import paramiko

        client = paramiko.SSHClient()
        if d.host_key:  # pin the server when the client gave us its key
            kind, _, b64 = d.host_key.strip().partition(" ")
            client.get_host_keys().add(d.host if d.port == 22 else f"[{d.host}]:{d.port}", kind,  # type: ignore[arg-type]
                                       paramiko.PKey.from_type_string(kind, base64.b64decode(b64.split()[0])))
        else:
            client.load_system_host_keys()
            client.set_missing_host_key_policy(paramiko.WarningPolicy())
        try:
            client.connect(d.host or "", port=d.port, username=d.username, password=d.password,
                           key_filename=d.private_key_path, timeout=30, allow_agent=False, look_for_keys=False)
            sftp = client.open_sftp()
            root = d.path or "."
            for name, data in files:
                tmp = f"{root}/.{name}.part"
                sftp.putfo(io.BytesIO(data), tmp)
                sftp.posix_rename(tmp, f"{root}/{name}")
        except paramiko.AuthenticationException as e:
            raise DeliveryError(f"SFTP sign-in failed: {e}") from e
        except paramiko.SSHException as e:
            raise DeliveryError(f"SFTP problem: {e}", retryable=True) from e
        finally:
            client.close()

    @staticmethod
    def _atomic_write(root: Path, fname: str, data: bytes, atomic: bool) -> None:
        if not atomic:
            (root / fname).write_bytes(data)
            return
        tmp_dir = root / ".tmp"
        tmp_dir.mkdir(exist_ok=True)
        tmp = tmp_dir / fname
        tmp.write_bytes(data)
        os.replace(tmp, root / fname)


def _escape_formula(v: str) -> str:
    risky = v[:1] in ("=", "+", "-", "@", "\t", "\r") and not re.fullmatch(r"[-+]?[\d.,]+%?", v)
    return "'" + v if risky else v
