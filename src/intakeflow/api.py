"""REST API and the review queue UI.

Reps see every held document with its flags next to the original PDF, fix
values inline (matching and validation re-run on save), then approve to
export or reject. Everything is also available as JSON for integrations.

Auth: set INTAKEFLOW_API_TOKEN (Bearer, for integrations) and/or
INTAKEFLOW_UI_USER + INTAKEFLOW_UI_PASSWORD (HTTP Basic, for the UI).
With neither set the server must only be exposed on localhost.
"""

from __future__ import annotations

import base64
import html
import logging
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

from .orchestrator import Pipeline

log = logging.getLogger(__name__)


def _auth(request: Request) -> str:
    token = os.environ.get("INTAKEFLOW_API_TOKEN")
    user, pw = os.environ.get("INTAKEFLOW_UI_USER"), os.environ.get("INTAKEFLOW_UI_PASSWORD")
    if not token and not (user and pw):
        return "anonymous"
    h = request.headers.get("authorization", "")
    if token and h.startswith("Bearer ") and secrets.compare_digest(h[7:], token):
        return "api"
    if user and pw and h.startswith("Basic "):
        try:
            u, _, p = base64.b64decode(h[6:]).decode().partition(":")
        except Exception:
            u, p = "", ""
        if secrets.compare_digest(u, user) and secrets.compare_digest(p, pw):
            return u
    raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": 'Basic realm="intakeflow"'})


def create_app(pipeline: Pipeline, poll: bool = False) -> FastAPI:
    app = FastAPI(title="IntakeFlow", version="0.1.0")
    p = pipeline

    if poll and p.connectors:
        def loop() -> None:
            while True:
                try:
                    jobs = p.poll_once()
                    if jobs:
                        log.info("poll: %d jobs", len(jobs))
                except Exception:
                    log.exception("poll failed")
                time.sleep(p.cfg.poll_interval_seconds)

        threading.Thread(target=loop, daemon=True, name="poller").start()

    def job_or_404(job_id: str):
        j = p.jobs.get(job_id)
        if not j:
            raise HTTPException(404, "job not found")
        return j

    # ------------------------------------------------------------------ JSON API

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "tenant": p.cfg.tenant, "jobs": p.jobs.counts()}

    @app.get("/api/jobs")
    def list_jobs(status: str | None = None, limit: int = 200, user: str = Depends(_auth)) -> list[dict]:
        return [
            {"id": j.id, "status": j.status, "document_type": j.document_type, "sender": j.sender,
             "subject": j.subject, "attachment": j.attachment_name, "created_at": j.created_at,
             "errors": sum(f.severity == "error" for f in j.flags),
             "warnings": sum(f.severity == "warning" for f in j.flags)}
            for j in p.jobs.list(status, limit)
        ]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, user: str = Depends(_auth)) -> dict:
        j = job_or_404(job_id)
        d = j.model_dump(mode="json")
        d["events"] = p.jobs.events(job_id)
        return d

    @app.get("/api/jobs/{job_id}/file")
    def get_file(job_id: str, user: str = Depends(_auth)) -> Response:
        data = p.jobs.load_file(job_or_404(job_id).sha256)
        if data is None:
            raise HTTPException(404, "file not stored")
        return Response(data, media_type="application/pdf")

    @app.get("/api/jobs/{job_id}/pages/{n}.png")
    def page_png(job_id: str, n: int, user: str = Depends(_auth)) -> Response:
        from . import pdf as pdfu

        j = job_or_404(job_id)
        data = p.jobs.load_file(j.sha256)
        if data is None or n < 0 or n >= pdfu.page_count(data):
            raise HTTPException(404, "page not found")
        rot = next((pg.rotation for pg in j.pages if pg.index == n), 0)
        return Response(pdfu.render_page_png(data, n, dpi=110, rotation=rot, max_side=1700), media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/jobs/{job_id}/preview.csv")
    def preview(job_id: str, user: str = Depends(_auth)) -> PlainTextResponse:
        j = job_or_404(job_id)
        if not j.document:
            raise HTTPException(409, "nothing extracted")
        return PlainTextResponse(p.exporter.render_csv(j, p.cfg.outputs[j.document_type or ""]))

    @app.post("/api/jobs/{job_id}/document")
    def update_doc(job_id: str, body: dict[str, Any], user: str = Depends(_auth)) -> dict:
        job_or_404(job_id)
        return p.update_document(job_id, body, actor=user).model_dump(mode="json")

    @app.post("/api/jobs/{job_id}/approve")
    def approve(job_id: str, user: str = Depends(_auth)) -> dict:
        job_or_404(job_id)
        return p.approve(job_id, actor=user).model_dump(mode="json")

    @app.post("/api/jobs/{job_id}/reject")
    def reject(job_id: str, body: dict[str, Any] | None = None, user: str = Depends(_auth)) -> dict:
        job_or_404(job_id)
        return p.reject(job_id, (body or {}).get("reason", ""), actor=user).model_dump(mode="json")

    @app.post("/api/jobs/{job_id}/retry")
    def retry(job_id: str, user: str = Depends(_auth)) -> dict:
        job_or_404(job_id)
        return p.retry(job_id).model_dump(mode="json")

    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...), sender: str = Form(""), subject: str = Form(""),
                     user: str = Depends(_auth)) -> list[dict]:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / Path(file.filename or "upload.pdf").name
            path.write_bytes(await file.read())
            jobs = p.process_file(path, sender=sender, subject=subject)
        return [{"id": j.id, "status": j.status, "flags": len(j.flags)} for j in jobs]

    @app.post("/api/poll")
    def poll_now(user: str = Depends(_auth)) -> list[dict]:
        return [{"id": j.id, "status": j.status} for j in p.poll_once()]

    @app.post("/api/reference/reload")
    def reload_refs(user: str = Depends(_auth)) -> dict:
        p.refs.load()
        return p.refs.stats()

    # ------------------------------------------------------------------ UI

    @app.get("/", response_class=HTMLResponse)
    def index(status: str | None = "needs_review", user: str = Depends(_auth)) -> str:
        jobs = p.jobs.list(status or None, 300)
        counts = p.jobs.counts()
        tabs = "".join(
            f'<a class="tab{" on" if (status or "") == s else ""}" href="/?status={s}">{lbl} ({counts.get(s, 0) if s else sum(counts.values())})</a>'
            for s, lbl in [("needs_review", "Needs review"), ("exported", "Exported"), ("failed", "Failed"),
                           ("ignored", "Ignored"), ("rejected", "Rejected"), ("", "All")]
        )
        rows = "".join(
            f"<tr><td><a href='/jobs/{j.id}'>{j.id}</a></td><td><span class='st {j.status}'>{j.status}</span></td>"
            f"<td>{html.escape(j.document_type or '')}</td><td>{html.escape(j.sender)}</td>"
            f"<td>{html.escape(j.attachment_name)}</td>"
            f"<td>{_val(j, 'po_number')}</td>"
            f"<td><b class='e'>{sum(f.severity == 'error' for f in j.flags)}</b> / "
            f"<b class='w'>{sum(f.severity == 'warning' for f in j.flags)}</b></td>"
            f"<td>{_local(j.created_at, p.cfg.timezone)}</td></tr>"
            for j in jobs
        ) or "<tr><td colspan=8 class='empty'>Nothing here.</td></tr>"
        body = f"""
<header><h1>IntakeFlow <small>{html.escape(p.cfg.tenant)}</small></h1>
<form class="up" method="post" action="/ui/upload" enctype="multipart/form-data">
<input type="file" name="file" accept=".pdf,.tif,.tiff,.png,.jpg" required><button>Process file</button></form></header>
<nav>{tabs}</nav>
<table class="list"><thead><tr><th>Job</th><th>Status</th><th>Type</th><th>From</th><th>File</th><th>Doc #</th><th>Err / Warn</th><th>Received</th></tr></thead>
<tbody>{rows}</tbody></table>"""
        return _page("Review queue", body)

    @app.post("/ui/upload")
    async def ui_upload(file: UploadFile = File(...), user: str = Depends(_auth)) -> Response:
        jobs = await upload(file=file, sender="", subject="", user=user)
        target = f"/jobs/{jobs[0]['id']}" if jobs else "/"
        return Response(status_code=303, headers={"Location": target})

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_page(job_id: str, user: str = Depends(_auth)) -> str:
        j = job_or_404(job_id)
        return _page(f"Job {j.id}", _job_html(p, j))

    return app


def _local(dt, tz: str) -> str:
    from zoneinfo import ZoneInfo

    try:
        return dt.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return dt.strftime("%Y-%m-%d %H:%M UTC")


def _val(job, name: str) -> str:
    if job.document and name in job.document.header:
        return html.escape(str(job.document.header[name].value or ""))
    return ""


def _job_html(p: Pipeline, j) -> str:
    import json

    flags = "".join(
        f"<li class='{f.severity}' data-field='{html.escape(f.field or '')}' onclick='jump(this.dataset.field)'><b>{html.escape(f.code)}</b>"
        f"{' · <code>' + html.escape(f.field) + '</code>' if f.field else ''} — {html.escape(f.message)}</li>"
        for f in sorted(j.flags, key=lambda f: {"error": 0, "warning": 1, "info": 2}[f.severity])
    ) or "<li class='ok'>No flags.</li>"
    can_act = j.status in ("needs_review", "failed", "exported") and j.document is not None
    actions = ""
    if can_act:
        actions = ("<button onclick='save()'>Save &amp; re-check</button>"
                   "<button class='primary' onclick='act(\"approve\")'>Approve &amp; export</button>"
                   "<button class='danger' onclick='act(\"reject\")'>Reject</button>")
    if j.status == "failed":
        actions += "<button onclick='act(\"retry\")'>Retry</button>"
    from . import pdf as pdfu

    data = p.jobs.load_file(j.sha256)
    n_pages = pdfu.page_count(data) if data else 0
    roles = {pg.index: pg.role for pg in j.pages}
    pages_html = "".join(
        f"<figure><figcaption>Page {i + 1}{' · ' + roles[i].replace('_', ' ') if roles.get(i, 'order_content') != 'order_content' else ''}"
        f"</figcaption><img loading='lazy' src='/api/jobs/{j.id}/pages/{i}.png' alt='page {i + 1}'></figure>"
        for i in range(n_pages)
    ) + f"<p><a href='/api/jobs/{j.id}/file' target='_blank'>Open original PDF</a></p>"
    doc_json = json.dumps(j.document.model_dump(mode="json") if j.document else None)
    flags_json = json.dumps([f.model_dump(mode="json") for f in j.flags])
    return f"""
<header><h1><a href="/">IntakeFlow</a> / {j.id} <span class='st {j.status}'>{j.status}</span></h1>
<div class="actions">{actions}</div></header>
<p class="meta">{html.escape(j.document_type or '')} · from {html.escape(j.sender)} · {html.escape(j.subject)} ·
<a href="/api/jobs/{j.id}/preview.csv" target="_blank">CSV preview</a>
{('· <span class=e>' + html.escape(j.error[:300]) + '</span>') if j.error else ''}</p>
<div class="split">
  <div class="pages">{pages_html}</div>
  <div class="panel">
    <h2>Flags</h2><ul class="flags">{flags}</ul>
    <h2>Header</h2><table id="hdr" class="kv"></table>
    <h2>Resolved from ERP</h2><table id="res" class="kv"></table>
    <h2>Line items</h2><div class="scroll"><table id="lines" class="grid"></table></div>
    <p><button onclick="addLine()">+ Add line</button></p>
  </div>
</div>
<script>
const JOB = "{j.id}";
const DOC = {doc_json};
const FLAGS = {flags_json};
const flagged = new Set(FLAGS.filter(f => f.field).map(f => f.field));
function esc(s) {{ return String(s ?? '').replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]); }}
function show(v) {{ return v && typeof v === 'object' ? JSON.stringify(v) : (v ?? ''); }}
function cell(path, fv) {{
  const empty = fv.value === null || fv.value === '';
  const cls = (!empty && fv.confidence < 0.8 ? 'low ' : '') + (flagged.has(path) || [...flagged].some(f => f.startsWith(path + '.')) ? 'flag' : '');
  const tip = esc((fv.evidence || '') + ' (confidence ' + Math.round((fv.confidence || 0) * 100) + '%, page ' + (fv.page || '?') + ')');
  if (fv.value && typeof fv.value === 'object') {{
    return '<div class="addr">' + Object.entries(fv.value).map(([k, v]) =>
      `<label><span>${{k.replace('_', ' ')}}</span><input class="${{cls}}" data-path="${{path}}" data-part="${{k}}" value="${{esc(v)}}" title="${{tip}}"></label>`).join('') + '</div>';
  }}
  return `<input class="${{cls}}" data-path="${{path}}" value="${{esc(show(fv.value))}}" title="${{tip}}">`;
}}
function render() {{
  if (!DOC) return;
  document.getElementById('hdr').innerHTML = Object.entries(DOC.header).map(([k, fv]) =>
    `<tr><th>${{k}}</th><td>${{cell('header.' + k, fv)}}</td></tr>`).join('');
  document.getElementById('res').innerHTML = Object.entries(DOC.resolved).map(([k, v]) =>
    `<tr><th>${{k}}</th><td>${{esc(show(v))}}</td></tr>`).join('') || '<tr><td>(none)</td></tr>';
  const cols = DOC.lines.length ? Object.keys(DOC.lines[0]) : [];
  const rcols = [...new Set(DOC.line_resolved.flatMap(r => Object.keys(r)))];
  let h = '<tr><th>#</th>' + cols.map(c => `<th>${{c}}</th>`).join('') + rcols.map(c => `<th class=r>${{c}}</th>`).join('') + '</tr>';
  DOC.lines.forEach((ln, i) => {{
    h += `<tr class="${{removed.has(i) ? 'removed' : ''}}" id="line-${{i}}"><td class="n">${{i + 1}}<button class="x" title="Remove / restore line" onclick="toggleLine(${{i}})">✕</button></td>` + cols.map(c => `<td>${{cell('lines[' + i + '].' + c, ln[c])}}</td>`).join('')
      + rcols.map(c => `<td class=r>${{esc(show((DOC.line_resolved[i] || {{}})[c]))}}</td>`).join('') + '</tr>';
  }});
  document.getElementById('lines').innerHTML = h;
  document.querySelectorAll('input[data-path]').forEach(el => el.addEventListener('change', () => commit(el)));
}}
const removed = new Set();
function toggleLine(i) {{ removed.has(i) ? removed.delete(i) : removed.add(i); dirty = true; render(); }}
function addLine() {{
  const keys = DOC.lines.length ? Object.keys(DOC.lines[0]) : [];
  DOC.lines.push(Object.fromEntries(keys.map(k => [k, {{value: null, confidence: 1, page: null, evidence: 'added by reviewer'}}])));
  DOC.line_resolved.push({{}}); dirty = true; render();
}}
let dirty = false;
function jump(field) {{
  if (!field) return;
  const m = field.match(/^lines\\[(\\d+)\\]/);
  const el = document.querySelector(`input[data-path="${{field}}"]`) || (m && document.querySelector(`#line-${{m[1]}} input`));
  if (el) {{ el.scrollIntoView({{block: 'center'}}); el.focus(); }}
}}
function parse(v) {{ const t = v.trim(); if (t === '') return null; if (t.startsWith('{{')) {{ try {{ return JSON.parse(t); }} catch (e) {{}} }} return t; }}
// Every edit goes straight into DOC so a re-render (add/remove line) never loses it.
function commit(el) {{
  const p = el.dataset.path; let fv;
  if (p.startsWith('header.')) fv = DOC.header[p.slice(7)];
  else {{ const m = p.match(/^lines\\[(\\d+)\\]\\.(.+)$/); fv = DOC.lines[+m[1]][m[2]]; }}
  if (el.dataset.part) {{ fv.value = fv.value || {{}}; fv.value[el.dataset.part] = el.value.trim() || null; }}
  else fv.value = parse(el.value);
  fv.confidence = 1.0; fv.evidence = 'edited by reviewer';
  dirty = true;
}}
async function save() {{
  document.querySelectorAll('input[data-path]').forEach(el => {{ if (el === document.activeElement) commit(el); }});
  const r = await fetch(`/api/jobs/${{JOB}}/document`, {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{header: DOC.header, lines: DOC.lines.filter((_, i) => !removed.has(i)), notes: DOC.notes}})}});
  if (!r.ok) return alert('Save failed: ' + await r.text());
  location.reload();
}}
async function act(a) {{
  if (document.activeElement && document.activeElement.dataset && document.activeElement.dataset.path) commit(document.activeElement);
  if (dirty && a === 'approve') {{
    alert('You have unsaved changes: saving and re-checking first. Approve again after reviewing the result.');
    await save(); return;
  }}
  let body = null;
  if (a === 'reject') {{ const reason = prompt('Reason for rejecting?'); if (reason === null) return; body = JSON.stringify({{reason}}); }}
  const r = await fetch(`/api/jobs/${{JOB}}/${{a}}`, {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body}});
  if (!r.ok) return alert(a + ' failed: ' + await r.text());
  location.reload();
}}
render();
</script>"""


_CSS = """
:root{--bg:#f6f7f9;--fg:#1d2330;--mut:#667085;--card:#fff;--line:#e3e6eb;--acc:#2f5bd3;--err:#c62828;--warn:#b26a00;--ok:#2e7d32}
@media (prefers-color-scheme: dark){:root{--bg:#14171c;--fg:#e6e8eb;--mut:#98a2b3;--card:#1c2027;--line:#2c323c;--acc:#7c9cff;--err:#ff6b6b;--warn:#f0b44c;--ok:#6fcf7a}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--fg);padding:16px 20px}
a{color:var(--acc)}header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:20px;margin:0}h1 small{color:var(--mut);font-weight:400}h2{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin:18px 0 6px}
nav{margin:14px 0;display:flex;gap:6px;flex-wrap:wrap}.tab{padding:6px 10px;border-radius:6px;text-decoration:none;color:var(--fg);border:1px solid var(--line);background:var(--card)}.tab.on{border-color:var(--acc);color:var(--acc)}
table{border-collapse:collapse;width:100%;background:var(--card)}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{font-weight:600}
.list th{background:var(--bg)}.empty{color:var(--mut);text-align:center;padding:30px}
.st{font-size:12px;padding:2px 8px;border-radius:10px;border:1px solid var(--line)}.st.needs_review{color:var(--warn)}.st.exported{color:var(--ok)}.st.failed,.st.rejected{color:var(--err)}
b.e,.e{color:var(--err)}b.w{color:var(--warn)}button{font:inherit;padding:6px 12px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer}
button.primary{background:var(--acc);border-color:var(--acc);color:#fff}button.danger{color:var(--err)}.actions{display:flex;gap:8px}
.meta{color:var(--mut)}.split{display:grid;grid-template-columns:minmax(300px,1fr) minmax(360px,1.2fr);gap:16px;height:calc(100vh - 130px)}
.pages{overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px;background:var(--card)}
.pages figure{margin:0 0 12px}.pages figcaption{font-size:12px;color:var(--mut);margin-bottom:4px}.pages img{width:100%;border:1px solid var(--line);background:#fff}
.addr{display:grid;grid-template-columns:1fr 1fr;gap:4px}.addr label{display:flex;flex-direction:column;font-size:11px;color:var(--mut)}.panel{overflow:auto;padding-right:4px}
.flags{list-style:none;padding:0;margin:0}.flags li{padding:6px 10px;border-left:3px solid var(--line);margin-bottom:4px;background:var(--card)}
.flags li.error{border-color:var(--err)}.flags li.warning{border-color:var(--warn)}.flags li.ok{border-color:var(--ok)}
.kv th{width:34%;color:var(--mut);font-weight:500}input{width:100%;min-width:70px;font:inherit;padding:3px 6px;border:1px solid var(--line);border-radius:4px;background:var(--card);color:var(--fg)}
input.low{background:color-mix(in srgb,var(--warn) 12%,var(--card))}input.flag{border-color:var(--err)}.scroll{overflow-x:auto}.grid td.r,.grid th.r{color:var(--mut);background:var(--bg)}
.up{display:flex;gap:8px;align-items:center}.flags li[data-field]:not([data-field=""]){cursor:pointer}
td.n{white-space:nowrap}button.x{margin-left:6px;padding:0 5px;font-size:11px;color:var(--mut)}tr.removed td{opacity:.4;text-decoration:line-through}
@media (max-width:900px){.split{grid-template-columns:1fr;height:auto}.pages{max-height:60vh}}
"""


def _page(title: str, body: str) -> str:
    return f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)} · IntakeFlow</title><style>{_CSS}</style></head><body>{body}</body></html>"
