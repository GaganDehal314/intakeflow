"""Export agent: renders the ERP import file and delivers it.

Layouts:
- line_per_row:  one row per line item, header values repeated (most common
                 for ERP flat-file sales-order imports).
- header_detail: an H record followed by L records (record type in column 1).
- header_only:   one row per document (e.g. invoice headers, AP vouchers).

Files are written atomically (temp name then rename) so an ERP folder watcher
never picks up a half-written file. A `.flags.json` sidecar carries the review
flags for audit or for ERPs that can attach notes on import.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import string
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..config import Destination, OutputColumn, OutputConfig
from ..models import Job, get_path, is_empty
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
        for i, ln in enumerate(c["lines"]):
            ln["line_no"] = i + 1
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

    def render_csv(self, job: Job, out: OutputConfig) -> str:
        rows = self.ctx.transform("before_export", self.rows(job, out), job, self.ctx.cfg)
        buf = io.StringIO()
        w = csv.writer(
            buf,
            delimiter=out.delimiter,
            lineterminator="\r\n" if out.line_terminator == "crlf" else "\n",
            quoting=csv.QUOTE_ALL if out.quote_all else csv.QUOTE_MINIMAL,
        )
        if out.include_header_row and out.layout != "header_detail":
            w.writerow([c.name for c in out.columns])
        w.writerows(rows)
        return buf.getvalue()

    def filename(self, job: Job, out: OutputConfig) -> str:
        name = _PathFormatter(self.context(job)).format(out.filename)
        stem, ext = os.path.splitext(name)
        return _safe_filename(stem) + (ext or ".csv")

    def run(self, job: Job) -> list[str]:
        out = self.ctx.cfg.outputs[job.document_type or ""]
        text = self.render_csv(job, out)
        fname = self.filename(job, out)
        flags_json = json.dumps(
            {"job_id": job.id, "status": job.status, "source_file": job.attachment_name,
             "flags": [f.model_dump() for f in job.flags]},
            indent=2, default=str,
        )
        written = []
        for d in out.destinations:
            written.append(self._deliver(d, out, fname, text, flags_json, job))
        return written

    # ------------------------------------------------------------------ delivery

    def _deliver(self, d: Destination, out: OutputConfig, fname: str, text: str, flags_json: str, job: Job) -> str:
        data = text.encode(out.encoding)
        sidecar = fname.rsplit(".", 1)[0] + ".flags.json"
        if d.type == "folder":
            root = self.ctx.cfg.resolve_path(d.path or "out")
            root.mkdir(parents=True, exist_ok=True)
            self._atomic_write(root, fname, data, out.atomic_writes)
            if out.write_flags_sidecar and job.flags:
                self._atomic_write(root, sidecar, flags_json.encode(), out.atomic_writes)
            return str(root / fname)
        if d.type == "sftp":
            import paramiko

            transport = paramiko.Transport((d.host, d.port))
            pkey = paramiko.RSAKey.from_private_key_file(d.private_key_path) if d.private_key_path else None
            transport.connect(username=d.username, password=d.password, pkey=pkey)
            try:
                sftp = paramiko.SFTPClient.from_transport(transport)
                remote_dir = d.path or "."
                tmp = f"{remote_dir}/.{fname}.part"
                sftp.putfo(io.BytesIO(data), tmp)
                sftp.posix_rename(tmp, f"{remote_dir}/{fname}")
                if out.write_flags_sidecar and job.flags:
                    sftp.putfo(io.BytesIO(flags_json.encode()), f"{remote_dir}/{sidecar}")
            finally:
                transport.close()
            return f"sftp://{d.host}/{d.path}/{fname}"
        if d.type == "webhook":
            import httpx

            r = httpx.post(
                d.url or "",
                headers=d.headers,
                json={"job_id": job.id, "filename": fname, "document_type": job.document_type,
                      "csv": text, "document": self.context(job), "flags": json.loads(flags_json)["flags"]},
                timeout=60,
            )
            r.raise_for_status()
            return f"{d.url}#{fname}"
        raise ValueError(d.type)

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
