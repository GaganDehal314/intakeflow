"""REST API, and the server behind the review screen (src/intakeflow/ui).

The screen is a static page that uses only this API, so anything a person can
do there a program can do with an API key. See auth.py for who may do what.
"""

from __future__ import annotations

import csv
import io
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import lru_cache
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import board, stats
from . import instructions as ins
from . import pdf as pdfu
from .auth import SSO_COOKIE, Auth, AuthError, Principal
from .config import TableSource
from .erp import DeliveryError
from .highlights import highlight_boxes
from .models import Attachment, Job, utcnow
from .orchestrator import Conflict, Pipeline, Runner
from .tabs import KINDS, TabError, Tabs

log = logging.getLogger(__name__)

UI = Path(__file__).parent / "ui"
MAX_FILE_MB = 32
MAX_FILES = 20

SECURITY_HEADERS = {
    # No inline scripts or styles and nothing from other sites: text on a document can never run as code.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def app_version() -> str:
    try:
        return package_version("intakeflow")
    except PackageNotFoundError:
        return "dev"


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=1000)


class SetupIn(LoginIn):
    code: str = ""
    name: str = ""


class DocumentIn(BaseModel):
    header: dict[str, Any] | None = None
    lines: list[dict[str, Any]] | None = None
    notes: str | None = None
    version: str | None = None


class MatchIn(BaseModel):
    where: str
    record: dict[str, Any]
    remember: bool = False
    version: str | None = None


class ApproveIn(BaseModel):
    accept_errors: bool = False
    version: str | None = None


class RejectIn(BaseModel):
    reason: str = Field(default="", max_length=1000)
    version: str | None = None


class PointIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    field: str | None = Field(default=None, max_length=200)


class FeedbackIn(BaseModel):
    """What is wrong with a reading. No points: read again with the instructions as they are now."""

    points: list[PointIn] = Field(default_factory=list, max_length=20)
    document_type: str | None = None
    version: str | None = None


class RuleIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    field: str | None = None  # a field name; empty: the rule is for the whole document


class InstructionIn(BaseModel):
    text: str
    based_on: int = 0  # the version that was open in the editor; 0 for a new file
    note: str = Field(default="", max_length=200)


class UserIn(BaseModel):
    email: str
    name: str = ""
    role: Literal["viewer", "reviewer", "admin"] = "reviewer"
    password: str | None = None


class UserPatch(BaseModel):
    role: Literal["viewer", "reviewer", "admin"] | None = None
    active: bool | None = None
    password: str | None = None


class PasswordIn(BaseModel):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


class KeyIn(BaseModel):
    name: str
    role: Literal["viewer", "reviewer"] = "reviewer"


def _summary(j: Job) -> dict[str, Any]:
    head = {k: v.value for k, v in j.document.header.items()} if j.document else {}
    resolved = j.document.resolved if j.document else {}
    number = next((str(head[k]) for k in head if k.endswith("_number") and head[k]), None)
    party = next((str(v) for k, v in resolved.items() if k.endswith("_name") and v), None) or next(
        (str(v) for k, v in head.items() if k.endswith("_name") and v), None)
    return {
        "id": j.id, "status": j.status, "document_type": j.document_type, "number": number, "party": party,
        "sender": j.sender, "subject": j.subject, "attachment": j.attachment_name, "part": j.meta.get("part"),
        "created_at": j.created_at, "updated_at": j.updated_at, "error": j.error,
        "errors": sum(f.severity == "error" for f in j.flags),
        "warnings": sum(f.severity == "warning" for f in j.flags),
        "first_flag": next((f.message for s in ("error", "warning") for f in j.flags if f.severity == s), None),
        "records": [{"destination": d.destination, "number": d.external_number or d.external_id, "url": d.url}
                    for d in j.deliveries if d.external_id or d.external_number],
        "feedback": f"{len(j.feedback)} point{'s' if len(j.feedback) > 1 else ''} of feedback" if j.feedback else None,
    }


class TabIn(BaseModel):
    name: str = Field(max_length=200)
    template: str = "starter"


class TabPatch(BaseModel):
    name: str = Field(max_length=200)


def create_app(pipeline: Pipeline, poll: bool = False, local_only: bool = True, start_workers: bool = True,
               auth_transport: httpx.BaseTransport | None = None, within: tuple[Auth, Tabs] | None = None) -> FastAPI:
    """`within`: this is the app of one tab, with the accounts and the list of tabs of the whole install."""
    p = pipeline
    auth = within[0] if within else Auth(p.jobs, p.cfg.auth, local_only=local_only, transport=auth_transport)
    runner = Runner(p, poll=poll)
    tabs = within[1] if within else Tabs(p, lambda q: create_app(q, poll=poll, within=(auth, tabs)), start_workers)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if start_workers:
            runner.start()
            tabs.start()
        yield
        tabs.stop()
        runner.shutdown()

    app = FastAPI(title="IntakeFlow", version=app_version(), lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.auth, app.state.runner = auth, runner

    @app.middleware("http")
    async def headers(request: Request, call_next: Callable) -> Response:
        size = request.headers.get("content-length", "")
        limit = MAX_FILES * MAX_FILE_MB if request.url.path.endswith("/api/upload") else MAX_FILE_MB
        if size.isdigit() and int(size) > limit * 2**20:
            return JSONResponse({"detail": "The upload is too large"}, 413)
        r = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            r.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            r.headers.setdefault("Cache-Control", "no-store")
        return r

    @app.exception_handler(Conflict)
    async def conflict(_: Request, e: Conflict) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, 409)

    @app.exception_handler(TabError)
    async def bad_tab(_: Request, e: TabError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, 400)

    @app.exception_handler(ins.InstructionError)
    async def bad_instruction(_: Request, e: ins.InstructionError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, 400)

    @app.exception_handler(AuthError)
    async def bad_account(_: Request, e: AuthError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, 400)

    def needs(role: str) -> Callable[[Request], Principal]:
        def dep(request: Request) -> Principal:
            return auth.require(request, role)
        return dep

    Viewer, Reviewer, Admin = Depends(needs("viewer")), Depends(needs("reviewer")), Depends(needs("admin"))

    def job_or_404(job_id: str) -> Job:
        j = p.jobs.get(job_id)
        if not j:
            raise HTTPException(404, "This document does not exist, or its data was deleted by the retention policy")
        return j

    # ------------------------------------------------------------------ signing in

    @app.get("/health")
    def health() -> JSONResponse:
        ok = p.jobs.ping()
        return JSONResponse({"ok": ok, "version": app.version}, 200 if ok else 503)

    @app.get("/api/session")
    def session(request: Request) -> dict:
        who = auth.identify(request)
        out: dict[str, Any] = {
            "signed_in": who is not None, "setup_needed": auth.unclaimed and not auth.open,
            "password_login": p.cfg.auth.password_login,
            "sso": p.cfg.auth.oidc.button_label if p.cfg.auth.oidc else None,
        }
        if who:
            out |= {"user": who.name, "role": who.role, "kind": who.kind, "tenant": p.cfg.tenant, "version": app.version,
                    "timezone": p.cfg.timezone, "document_types": [d.name for d in p.cfg.document_types],
                    "approve_every_document": p.cfg.review.approve_every_document, "inboxes": len(p.connectors), "tabs": tabs.listing(), "matching": bool(p.cfg.reference.matchers)}
        return out

    @app.post("/api/login")
    def login(body: LoginIn, request: Request, response: Response) -> dict:
        auth.login(request, response, body.email, body.password)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response) -> dict:
        auth.logout(request, response)
        return {"ok": True}

    @app.post("/api/setup")
    def setup(body: SetupIn, request: Request, response: Response) -> dict:
        auth.setup(request, response, body.code, body.email, body.name, body.password)
        return {"ok": True}

    @app.post("/api/password")
    def change_password(body: PasswordIn, request: Request, response: Response, who: Principal = Viewer) -> dict:
        if who.kind != "user":
            raise HTTPException(400, "Only for people with an account")
        from .auth import check_password

        ip = request.client.host if request.client else ""
        auth.throttle.check(ip, who.name)
        u = auth.store.user(who.id) or {}
        if not check_password(body.current, u.get("password_hash")):
            auth.throttle.failed(ip, who.name)
            raise HTTPException(400, "The current password is wrong")
        auth.update_user(who.id, password=body.new)  # signs out every session
        auth._start_session(request, response, who.id)
        return {"ok": True}

    def _sso_problem(message: str) -> RedirectResponse:
        r = RedirectResponse("/?" + urlencode({"problem": message}), 303)
        r.delete_cookie(SSO_COOKIE, path="/auth")
        return r

    @app.get("/auth/sso")
    def sso_start(request: Request) -> Response:
        if not auth.oidc:
            raise HTTPException(404, "Single sign-on is not configured")
        try:
            url, cookie = auth.oidc.start()
        except (httpx.HTTPError, AuthError, KeyError, ValueError) as e:
            log.error("single sign-on: %s", e)
            return _sso_problem("The sign-in provider cannot be reached")
        r = RedirectResponse(url, 303)
        r.set_cookie(SSO_COOKIE, cookie, max_age=600, httponly=True, samesite="lax", secure=auth._secure(request), path="/auth")
        return r

    @app.get("/auth/callback")
    def sso_finish(request: Request, code: str = "", state: str = "", error: str = "") -> Response:
        if not auth.oidc:
            raise HTTPException(404, "Single sign-on is not configured")
        if error or not code:
            return _sso_problem("Sign-in was cancelled or refused")
        r = RedirectResponse("/", 303)
        try:
            email, name = auth.oidc.finish(code, state, request.cookies.get(SSO_COOKIE, ""))
            auth.sso_login(request, r, email, name)
        except AuthError as e:
            return _sso_problem(str(e))
        r.delete_cookie(SSO_COOKIE, path="/auth")
        return r

    # ------------------------------------------------------------------ documents

    @app.get("/api/jobs")
    def list_jobs(status: str = "", search: str = "", document_type: str = "", limit: int = 50, offset: int = 0,
                  who: Principal = Viewer) -> dict:
        limit, offset = max(1, min(limit, 200)), max(0, offset)
        jobs = p.jobs.list(status or None, limit, offset, search.strip() or None, document_type or None)
        return {"items": [_summary(j) for j in jobs],
                "total": p.jobs.total(status or None, search.strip() or None, document_type or None),
                "counts": p.jobs.counts(), "processing": p.jobs.open_packets(), "budget": p.budget()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, who: Principal = Viewer) -> dict:
        j = job_or_404(job_id)
        d = j.model_dump(mode="json", exclude={"original"})
        d["version"] = j.updated_at.isoformat()
        d["events"] = p.jobs.events(job_id)
        d["siblings"] = [_summary(s) for s in p.jobs.packet_jobs(j.packet_id) if s.id != j.id]
        try:
            dt = p.cfg.doc_type(j.document_type or "")
            d["definition"] = {"header": [f.model_dump(include={"name", "type", "required", "enum_values", "description"}) for f in dt.header_fields],
                               "lines": [f.model_dump(include={"name", "type", "required", "enum_values", "description"}) for f in dt.line_item_fields]}
        except KeyError:  # ignored, or the type was removed from the config
            d["definition"] = {"header": [], "lines": []}
        d["matchers"] = [{"name": m.name, "level": m.level} for m in p.cfg.reference.matchers]
        d["min_confidence"] = p.cfg.review.min_field_confidence
        d["instructions_now"] = p.jobs.instructions().versions
        d["file_stored"] = p.jobs.load_file(j.sha256) is not None
        return d

    def _pdf(j: Job) -> bytes:
        data = p.jobs.load_file(j.sha256)
        if data is None:
            raise HTTPException(404, "The original is no longer stored")
        return data

    @app.get("/api/jobs/{job_id}/file")
    def get_file(job_id: str, who: Principal = Viewer) -> Response:
        j = job_or_404(job_id)
        name = quote(Path(j.attachment_name or "document").stem + ".pdf")
        # sandbox: scripts inside a hostile PDF or a sniffed file get no access to this site
        return Response(_pdf(j), media_type="application/pdf", headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{name}", "Content-Security-Policy": "sandbox; default-src 'none'"})

    @app.get("/api/jobs/{job_id}/pages")
    def pages(job_id: str, who: Principal = Viewer) -> dict:
        """Page list, and where on each page the values were read."""
        j = job_or_404(job_id)
        data = _pdf(j)
        info = {pg.index: pg for pg in j.pages}
        shown = sorted(info) or range(pdfu.page_count(data))
        try:
            boxes = highlight_boxes(j, data)
        except Exception:  # damaged PDFs must not block the review
            log.exception("highlights for %s", job_id)
            boxes = {}
        return {"pages": [{"number": i + 1, "role": info[i].role if i in info else "order_content",
                           "text": info[i].has_text_layer if i in info else True} for i in shown], "boxes": boxes}

    @lru_cache(maxsize=64)
    def _png(sha: str, n: int, rotation: int) -> bytes:
        data = p.jobs.load_file(sha)
        if data is None or not 0 <= n < pdfu.page_count(data):
            raise HTTPException(404, "There is no such page")
        return pdfu.render_page_png(data, n, dpi=130, rotation=rotation, max_side=1900)

    @app.get("/api/jobs/{job_id}/pages/{number}.png")
    def page_png(job_id: str, number: int, who: Principal = Viewer) -> Response:
        j = job_or_404(job_id)
        _pdf(j)  # deleted originals must not be served from the cache
        rot = next((pg.rotation for pg in j.pages if pg.index == number - 1), 0)
        return Response(_png(j.sha256, number - 1, rot), media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/jobs/{job_id}/output")
    def output(job_id: str, who: Principal = Viewer) -> Response:
        """The export file this document would produce, or produced."""
        j = job_or_404(job_id)
        if not j.document:
            raise HTTPException(409, "Nothing has been read from this document yet")
        out = p.cfg.outputs[j.document_type or ""]
        data, _ = p.exporter.render(j)
        kind = {"csv": "text/csv; charset=utf-8", "json": "application/json",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[out.format]
        return Response(data, media_type=kind, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(p.exporter.filename(j, out))}"})

    @app.post("/api/jobs/{job_id}/document")
    def update_doc(job_id: str, body: DocumentIn, who: Principal = Reviewer) -> dict:
        job_or_404(job_id)
        doc = body.model_dump(exclude={"version"}, exclude_none=True)
        return _summary(p.update_document(job_id, doc, actor=who.name, version=body.version))

    @app.get("/api/jobs/{job_id}/match")
    def match_options(job_id: str, where: str, q: str = "", who: Principal = Viewer) -> dict:
        job_or_404(job_id)
        return p.match_options(job_id, where, q.strip())

    @app.post("/api/jobs/{job_id}/match")
    def match(job_id: str, body: MatchIn, who: Principal = Reviewer) -> dict:
        job_or_404(job_id)
        return _summary(p.choose_match(job_id, body.where, body.record, body.remember, actor=who.name, version=body.version))

    @app.post("/api/jobs/{job_id}/approve")
    def approve(job_id: str, body: ApproveIn | None = None, who: Principal = Reviewer) -> dict:
        job_or_404(job_id)
        body = body or ApproveIn()
        return _summary(p.approve(job_id, actor=who.name, accept_errors=body.accept_errors, version=body.version))

    @app.post("/api/jobs/{job_id}/reject")
    def reject(job_id: str, body: RejectIn | None = None, who: Principal = Reviewer) -> dict:
        job_or_404(job_id)
        body = body or RejectIn()
        return _summary(p.reject(job_id, body.reason, actor=who.name, version=body.version))

    @app.post("/api/jobs/{job_id}/retry")
    def retry(job_id: str, who: Principal = Reviewer) -> dict:
        job_or_404(job_id)
        return _summary(p.retry(job_id, actor=who.name))

    @app.post("/api/jobs/{job_id}/feedback", status_code=202)
    def feedback(job_id: str, body: FeedbackIn, who: Principal = Reviewer) -> dict:
        """Say what is wrong and have the document read again. The answer comes with the document once it is read."""
        job_or_404(job_id)
        j = p.ask_again(job_id, [x.model_dump() for x in body.points], body.document_type, actor=who.name, version=body.version)
        runner.notify()
        return _summary(j)

    @app.post("/api/jobs/{job_id}/feedback/{point_id}/rule")
    def keep_as_rule(job_id: str, point_id: str, body: RuleIn, who: Principal = Admin) -> dict:
        """Add a point to the field rules, so that it holds for every document read from now on."""
        with p._job_locks[job_id]:
            j = job_or_404(job_id)
            point = next((f for f in j.feedback if f.id == point_id), None)
            if point is None:
                raise HTTPException(404, "There is no such point")
            if point.rule:
                raise Conflict(f"This point is already in {point.rule['file']}")
            now = next((f for f in p.jobs.instruction_files() if f["name"] == ins.FIELDS), None)
            text = ins.clean_text(ins.add_rule(now["text"] if now else ins.STARTERS[ins.FIELDS], body.field or None, body.text, p.cfg))
            v = _save(ins.FIELDS, text, who, now["version"] if now else 0, f"From feedback on {_summary(j)['number'] or j.attachment_name or j.id}"[:200])
            point.rule = {"file": ins.FIELDS, "version": v, "by": who.name}
            p.jobs.save(j)
            p.jobs.event(j.id, who.name, "kept_as_rule", {"file": ins.FIELDS, "version": v})
        return {"file": ins.FIELDS, "version": v}

    # ------------------------------------------------------------------ the company's written instructions

    def _save(name: str, text: str, who: Principal, based_on: int, note: str = "", deleted: bool = False) -> int:
        v = p.jobs.save_instruction(name, text, who.name, based_on, note, deleted)
        if v is None:
            raise Conflict("Someone else changed this file while you had it open. Reload to see their version.")
        log.info("instructions %s version %d by %s", name, v, who.name)
        return v

    @app.get("/api/instructions")
    def list_instructions(who: Principal = Viewer) -> dict:
        files = p.jobs.instruction_files()
        have = {f["name"] for f in files}
        used = p.jobs.instructions().versions
        fields: dict[str, dict[str, Any]] = {}
        for d in p.cfg.document_types:
            for level, table in (("document", d.header_fields), ("line", d.line_item_fields)):
                for f in table:
                    fields.setdefault(f.name, {"name": f.name, "description": f.description, "level": level, "document_types": []})["document_types"].append(d.name)
        return {
            "files": [{k: f[k] for k in ("name", "version", "text", "author", "at", "note")}
                      | {"headings": ins.headings(f["text"], p.cfg), "in_use": f["name"] in used} for f in files],
            "starters": [{"name": n, "text": t} for n, t in ins.STARTERS.items() if n not in have],
            "max_files": ins.MAX_FILES, "max_chars": ins.MAX_CHARS, "fields": list(fields.values()), "outdated": len(p.outdated())}

    @app.post("/api/instructions/check")
    def check_instruction(body: InstructionIn, who: Principal = Viewer) -> dict:
        """How the headings of a text are understood, before it is saved."""
        return {"headings": ins.headings(ins.clean_text(body.text), p.cfg)}

    @app.post("/api/instructions/apply", status_code=202)
    def apply_instructions(who: Principal = Reviewer) -> dict:
        """Read every waiting document again that was read with older instructions."""
        n = 0
        for j in p.outdated():
            try:
                p.ask_again(j.id, actor=who.name)
                n += 1
            except Conflict as e:  # it was opened or approved in the meantime
                log.info("%s not read again: %s", j.id, e)
        runner.notify()
        return {"queued": n}

    @app.get("/api/instructions/{name}")
    def download_instruction(name: str, who: Principal = Viewer) -> Response:
        f = next((f for f in p.jobs.instruction_files() if f["name"] == name), None)
        if f is None:
            raise HTTPException(404, "There is no such file")
        return Response(f["text"], media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f"attachment; filename={f['name']}"})

    @app.get("/api/instructions/{name}/versions")
    def instruction_versions(name: str, who: Principal = Viewer) -> list[dict]:
        return p.jobs.instruction_versions(name)

    @app.put("/api/instructions/{name}")
    def save_instruction(name: str, body: InstructionIn, who: Principal = Admin) -> dict:
        name = ins.clean_name(name)
        files = {f["name"]: f for f in p.jobs.instruction_files()}
        if name not in files and len(files) >= ins.MAX_FILES:
            raise HTTPException(400, f"There can be {ins.MAX_FILES} files. Put this into one of them, or delete one first.")
        text = ins.clean_text(body.text)
        if name in files and files[name]["text"] == text and body.based_on == files[name]["version"]:
            return {"name": name, "version": body.based_on, "changed": False}
        return {"name": name, "version": _save(name, text, who, body.based_on, body.note), "changed": True}

    @app.delete("/api/instructions/{name}")
    def delete_instruction(name: str, based_on: int, who: Principal = Admin) -> dict:
        """The file no longer counts. Its versions stay and can be restored."""
        if name not in {f["name"] for f in p.jobs.instruction_files()}:
            raise HTTPException(404, "There is no such file")
        _save(name, "", who, based_on, "Deleted", deleted=True)
        return {"ok": True}

    # ------------------------------------------------------------------ sending documents in

    @app.post("/api/upload", status_code=202)
    def upload(files: list[UploadFile] = File(...), sender: str = Form(""), subject: str = Form(""), body: str = Form(""),
               who: Principal = Reviewer) -> dict:
        """Files sent together are treated as one message (their documents are checked against each other)."""
        if len(files) > MAX_FILES:
            raise HTTPException(413, f"Send at most {MAX_FILES} files at once")
        got: list[tuple[str, bytes]] = []
        for f in files:
            data = f.file.read(MAX_FILE_MB * 2**20 + 1)
            name = re.sub(r"[\x00-\x1f/\\]", "_", Path(f.filename or "upload.pdf").name)[:200]
            if len(data) > MAX_FILE_MB * 2**20:
                raise HTTPException(413, f"{name} is larger than {MAX_FILE_MB} MB")
            if not data or not pdfu.is_supported(Attachment(filename=name, content_type=pdfu.guess_type(name), data=data)):
                raise HTTPException(415, f"{name}: use a PDF, a page image (TIFF, PNG, JPG), Excel, Word or CSV file")
            got.append((name, data))
        pid = p.enqueue_files(got, sender=sender, subject=subject, body=body)
        runner.notify()
        return {"upload_id": pid, "status": "queued"}

    @app.get("/api/uploads/{upload_id}")
    def upload_status(upload_id: str, who: Principal = Viewer) -> dict:
        k = p.jobs.packet(upload_id)
        if not k:
            raise HTTPException(404, "There is no such upload")
        return {"upload_id": upload_id, "status": k["status"], "error": k["error"],
                "documents": [_summary(j) for j in p.jobs.packet_jobs(upload_id)]}

    @app.post("/api/poll")
    def poll_now(who: Principal = Reviewer) -> dict:
        jobs = p.poll_once()
        return {"documents": [_summary(j) for j in jobs], "sources": p.poll_status}

    # ------------------------------------------------------------------ dashboard and learning

    @app.get("/api/stats")
    def dashboard(days: int = 30, who: Principal = Viewer) -> dict:
        days = max(1, min(days, 365))
        return stats.summarize(p.jobs.since(utcnow() - timedelta(days=days)), p.cfg, days)

    @app.get("/api/learned")
    def learned(who: Principal = Viewer) -> list[dict]:
        return p.jobs.list_learned()

    @app.delete("/api/learned/{lid}")
    def forget(lid: str, who: Principal = Reviewer) -> dict:
        if not p.jobs.forget(lid):
            raise HTTPException(404, "That was already removed")
        log.info("learned match %s removed by %s", lid, who.name)
        return {"ok": True}

    # ------------------------------------------------------------------ settings

    def _columns_used(table: str) -> set[str]:
        used: set[str] = set()
        for m in p.cfg.reference.matchers:
            for s in m.strategies:
                if s.table == table:
                    used |= {c for k in s.keys for c in k.columns} | set(s.scope) | set(s.set.values())
            for e in m.enrich:
                if e.table == table:
                    used |= set(e.where) | set(e.set.values())
        for r in p.cfg.rules:
            if r.table == table:
                used |= set(r.where) | ({r.column} if r.column else set())
        return used

    def _table_info(name: str, t: TableSource) -> dict[str, Any]:
        path = p.cfg.resolve_path(t.path) if t.path else None
        return {"name": name, "source": t.source, "rows": len(p.refs.table(name)), "can_upload": t.source == "csv",
                "columns": sorted(_columns_used(name)),
                "updated_at": path.stat().st_mtime if path and path.exists() else None}

    @app.get("/api/settings")
    def settings(who: Principal = Viewer) -> dict:
        """What this install does, in plain terms. Secrets are never included."""
        c = p.cfg
        try:
            p.refs.ensure_fresh()
        except Exception as e:  # shown on the page instead of breaking it
            p.refs.error = f"{type(e).__name__}: {e}"
        return {
            "reference_error": p.refs.error,
            "tenant": c.tenant, "timezone": c.timezone, "version": app.version,
            "document_types": [{"name": d.name, "description": d.description, "header_fields": len(d.header_fields), "line_fields": len(d.line_item_fields),
                                "destinations": [p.exporter.label(x) for x in c.outputs[d.name].destinations]} for d in c.document_types],
            "sources": [{"name": x.name, "type": getattr(x, "type", ""), "status": p.poll_status.get(x.name)} for x in p.connectors],
            "tables": [_table_info(n, t) for n, t in c.reference.tables.items()],
            "connections": [{"name": n, "type": x.type} for n, x in c.connections.items()],
            "rules": [{"id": r.id, "type": r.type, "severity": r.severity} for r in c.rules],
            "review": c.review.model_dump(), "budget": p.budget(),
            "model": {"provider": c.agents.provider, "name": c.agents.extractor.model, "second_reading": c.agents.verify},
            "retention": {"originals_days": c.storage.keep_documents_days, "data_days": c.storage.keep_data_days},
            "database": "SQLite" if p.jobs.is_sqlite else "Postgres",
        }

    @app.post("/api/reference/reload")
    def reload_refs(who: Principal = Reviewer) -> dict:
        p.refs.load()
        return {"tables": [_table_info(n, t) for n, t in p.cfg.reference.tables.items()]}

    @app.get("/api/reference/{table}.csv")
    def download_table(table: str, who: Principal = Viewer) -> Response:
        t = p.cfg.reference.tables.get(table)
        if t is None or t.source != "csv":
            raise HTTPException(404, "There is no such file")
        return Response(p.cfg.resolve_path(t.path or "").read_bytes(), media_type="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={table}.csv"})

    @app.put("/api/reference/{table}")
    def replace_table(table: str, file: UploadFile = File(...), who: Principal = Admin) -> dict:
        """Replace a reference CSV. The previous file is kept next to it as .previous."""
        t = p.cfg.reference.tables.get(table)
        if t is None or t.source != "csv":
            raise HTTPException(404, "This table is not a CSV file")
        data = file.file.read(MAX_FILE_MB * 2**20 + 1)
        if len(data) > MAX_FILE_MB * 2**20:
            raise HTTPException(413, f"The file is larger than {MAX_FILE_MB} MB")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")  # what Excel writes on Windows
        rows = list(csv.DictReader(io.StringIO(text)))
        missing = sorted(_columns_used(table) - set(rows[0] if rows else []))
        if not rows:
            raise HTTPException(400, "The file has no rows")
        if missing:
            raise HTTPException(400, f"The file has no column named {', '.join(missing)}")
        path = p.cfg.resolve_path(t.path or "")
        if path.exists():
            path.with_name(path.name + ".previous").write_bytes(path.read_bytes())
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(text, encoding="utf-8", newline="")
        tmp.replace(path)
        p.refs.load()
        log.info("reference table %s replaced by %s (%d rows)", table, who.name, len(rows))
        return _table_info(table, t)

    @app.post("/api/connections/{name}/test")
    def test_connection(name: str, who: Principal = Admin) -> dict:
        if name not in p.cfg.connections:
            raise HTTPException(404, "There is no such connection")
        try:
            return {"ok": True, "message": p.connections.get(name).test()}
        except (DeliveryError, OSError, ValueError) as e:
            return {"ok": False, "message": str(e)[:600]}

    @app.get("/api/users")
    def users(who: Principal = Admin) -> list[dict]:
        return [{**{k: v for k, v in u.items() if k != "password_hash"}, "has_password": bool(u["password_hash"]),
                 "me": u["id"] == who.id} for u in auth.store.users()]

    @app.post("/api/users", status_code=201)
    def add_user(body: UserIn, request: Request, response: Response, who: Principal = Admin) -> dict:
        first = auth.unclaimed
        if first and body.role != "admin":
            raise HTTPException(400, "The first account must be an administrator")
        u = auth.create_user(body.email, body.name, body.role, body.password)
        if first:  # from now on people have to sign in; do not lock out whoever just did this
            auth._start_session(request, response, u["id"])
        return {"id": u["id"]}

    @app.patch("/api/users/{uid}")
    def edit_user(uid: str, body: UserPatch, who: Principal = Admin) -> dict:
        try:
            auth.update_user(uid, body.role, body.active, body.password)
        except KeyError:
            raise HTTPException(404, "There is no such account") from None
        return {"ok": True}

    @app.get("/api/keys")
    def keys(who: Principal = Admin) -> list[dict]:
        return auth.store.api_keys()

    @app.post("/api/keys", status_code=201)
    def add_key(body: KeyIn, who: Principal = Admin) -> dict:
        kid, key = auth.create_key(body.name, body.role, who.name)
        return {"id": kid, "key": key}

    @app.delete("/api/keys/{kid}")
    def revoke_key(kid: str, who: Principal = Admin) -> dict:
        if not auth.store.revoke_api_key(kid):
            raise HTTPException(404, "There is no such key")
        return {"ok": True}

    # ------------------------------------------------------------------ layouts: groups, rules, corrections

    def doc_type(name: str | None) -> Any:
        dt = next((t for t in p.cfg.document_types if t.name == name), None) if name else None
        if name and dt is None:
            raise HTTPException(404, "There is no such document type")
        return dt or max(p.cfg.document_types, key=lambda t: p.jobs.total(document_type=t.name))

    @app.get("/api/layouts")
    def layouts(type: str | None = None, who: Principal = Viewer) -> dict:
        return {**board.collect(p, doc_type(type)), "can_edit": who.can("reviewer")}

    @app.put("/api/layouts/{type}")
    def save_layouts(type: str, body: board.State, who: Principal = Reviewer) -> dict:
        dt = doc_type(type)
        known = len(board.load(p, dt).history)
        for e in body.history[known:]:
            e.by, e.at = who.name, utcnow().isoformat()
        try:
            return {"state": board.save(p, dt, body).model_dump()}
        except Conflict:
            raise  # answered as 409, like everywhere else
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/layouts/pages/{job_id}.png")
    def layout_page(job_id: str, who: Principal = Viewer) -> Response:
        png = board.page_image(p, job_or_404(job_id))
        if png is None:
            raise HTTPException(410, "The original was deleted by the retention policy")
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    # ------------------------------------------------------------------ tabs: one per client

    @app.get("/api/tabs")
    def list_tabs(who: Principal = Viewer) -> dict:
        return {"tabs": tabs.listing(), "templates": [{"id": k, "name": v} for k, v in KINDS.items()]}

    @app.post("/api/tabs", status_code=201)
    def add_tab(body: TabIn, who: Principal = Admin) -> dict:
        tab = tabs.add(body.name, body.template)
        log.info("tab %s added by %s", tab, who.name)
        return {"id": tab}

    @app.patch("/api/tabs/{tab}")
    def rename_tab(tab: str, body: TabPatch, who: Principal = Admin) -> dict:
        try:
            tabs.rename(tab, body.name)
        except KeyError:
            raise HTTPException(404, "There is no such tab") from None
        return {"ok": True}

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def no_such_api(rest: str) -> Response:
        raise HTTPException(404, "There is no such address")

    # ------------------------------------------------------------------ the review screen

    @app.get("/ui/{name}")
    def asset(name: str) -> FileResponse:
        if name not in {"app.js", "style.css", "icon.svg", "layouts.js", "layouts.css", "zones.js", "side.js"}:
            raise HTTPException(404, "not found")
        return FileResponse(UI / name, headers={"Cache-Control": "no-cache"})

    @app.get("/layouts")
    def layouts_page() -> FileResponse:
        return FileResponse(UI / "layouts.html", media_type="text/html", headers={"Cache-Control": "no-cache"})

    if not within:
        tabs.main_app = app
        app.mount("/tab", tabs)

    @app.get("/{path:path}")
    def index(path: str) -> FileResponse:
        return FileResponse(UI / "index.html", media_type="text/html", headers={"Cache-Control": "no-cache"})

    return app
