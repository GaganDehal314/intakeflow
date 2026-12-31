"""Orchestrator: runs the agent pipeline for every inbound message.

    message (email, upload, dropped file)
      -> normalize attachments to PDF
      -> TriageAgent    scans and multi-page files: page roles, rotation, where documents start
         ClassifierAgent  everything else: is this a document we process, and which type
      -> one job per document, in parallel:  ExtractionAgent [-> VerifierAgent]
      -> per job:  MatchingAgent -> ValidationAgent (sees the message's other documents)
      -> review policy -> ExportAgent, or hold in the review queue

The flow itself is plain code: each agent has one job and a typed contract,
which keeps behaviour predictable, testable and cheap. Model judgement is used
only where it adds value (reading documents, choosing between candidates).
"""

from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import pdf as pdfu
from .agents import (
    AgentContext,
    ClassifierAgent,
    EconomyReader,
    ExportAgent,
    ExtractionAgent,
    MatchingAgent,
    TriageAgent,
    ValidationAgent,
    VerifierAgent,
)
from .agents.extraction import Review
from .agents.matching import alias_scope, alias_value, row_identity
from .agents.triage import split_pages
from .config import DocumentType, Matcher, TenantConfig
from .connectors import Connector, Outcome, build_connectors
from .erp import Connections
from .instructions import Instructions
from .llm import LLM, LLMError, build_llm, reading_part, track_usage
from .models import Attachment, ExtractedDocument, Feedback, FieldValue, Flag, InboundMessage, Job, PageInfo, get_path, is_empty, new_id, utcnow
from .reference import ReferenceStore
from .store import JobStore

log = logging.getLogger(__name__)

API_DESTINATIONS = {"rest", "netsuite", "quickbooks"}
RETRY_MINUTES = [2, 10, 30, 120, 360]  # waits before each automatic retry


class Conflict(ValueError):
    """The action does not fit the document's current state (shown to the person as is)."""


def job_meta(job: Job) -> dict[str, Any]:
    m = re.search(r"@([A-Za-z0-9.-]+)", job.sender or "")
    return {**job.meta, "sender": job.sender, "sender_domain": m.group(1).lower() if m else "",
            "subject": job.subject, "attachment": job.attachment_name, "document_type": job.document_type,
            "job_id": job.id}


def changed_fields(before: ExtractedDocument | None, after: ExtractedDocument | None) -> list[str]:
    """Paths whose value differs between the first extraction and what a person approved."""
    if before is None or after is None:
        return []
    out = [f"header.{k}" for k in after.header if _differs(before.header.get(k), after.header[k])]
    if len(before.lines) != len(after.lines):
        return out + ["lines"]
    for i, (a, b) in enumerate(zip(before.lines, after.lines)):
        out += [f"lines[{i}].{k}" for k in b if _differs(a.get(k), b[k])]
    return out


def _differs(a: Any, b: Any) -> bool:
    x, y = a.value if a else None, b.value if b else None
    if is_empty(x) and is_empty(y):
        return False
    try:
        return abs(float(x) - float(y)) > 1e-9
    except (TypeError, ValueError):
        return str(x) != str(y)


def changed_values(before: ExtractedDocument | None, after: ExtractedDocument | None) -> list[dict[str, Any]]:
    """What a new reading changed, for the person who asked for it."""
    if before is None or after is None:
        return []
    a, b = before.to_plain(), after.to_plain()
    out = []
    for path in changed_fields(before, after):
        m = re.fullmatch(r"lines\[(\d+)\]\.(\w+)", path)
        if path == "lines":
            out.append({"field": path, "before": len(before.lines), "after": len(after.lines)})
        elif m:
            out.append({"field": path, "before": a["lines"][int(m[1])].get(m[2]), "after": b["lines"][int(m[1])].get(m[2])})
        else:
            k = path.removeprefix("header.")
            out.append({"field": path, "before": a["header"].get(k), "after": b["header"].get(k)})
    return out


class Pipeline:
    def __init__(
        self,
        cfg: TenantConfig,
        llm: LLM | None = None,
        jobs: JobStore | None = None,
        connectors: list[Connector] | None = None,
        connections: Connections | None = None,
        purse: JobStore | None = None,
    ):
        self.cfg = cfg
        data_dir = cfg.resolve_path(cfg.storage.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.jobs = jobs or JobStore(data_dir, cfg.storage.database_url)
        self.purse = purse or self.jobs  # where the day's model cost is counted; tabs share the main one
        self.llm = llm or build_llm(cfg.agents)
        self.connections = connections or Connections(cfg)
        self.refs = ReferenceStore(cfg, self.connections)
        self.ctx = AgentContext(cfg=cfg, llm=self.llm, refs=self.refs, already_exported=self.jobs.already_exported,
                                find_learned=self.jobs.find_learned, connections=self.connections,
                                load_file=self.jobs.load_file, instructions=self.jobs.instructions)
        self.ctx.load_plugins()
        self.connectors = connectors if connectors is not None else build_connectors(cfg)
        self.classifier = ClassifierAgent(self.ctx)
        self.triage = TriageAgent(self.ctx)
        self.extractor = ExtractionAgent(self.ctx)
        self.reader = EconomyReader(self.ctx, self.jobs)
        self.verifier = VerifierAgent(self.ctx)
        self.matcher = MatchingAgent(self.ctx)
        self.validator = ValidationAgent(self.ctx)
        self.exporter = ExportAgent(self.ctx)
        self.duplicate_rules = {
            d.name: [(r.field or "", r.scope_field) for r in cfg.rules
                     if r.type == "duplicate" and (not r.document_types or d.name in r.document_types)]
            for d in cfg.document_types
        }
        self.jobs.reindex_exported(self.duplicate_rules)
        self._pool = ThreadPoolExecutor(cfg.workers, thread_name_prefix="document")
        self._release_lock = threading.Lock()  # one duplicate check + claim at a time
        self._job_locks: dict[str, threading.RLock] = defaultdict(threading.RLock)
        self.poll_status: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ polling

    def poll_once(self, limit: int = 50) -> list[Job]:
        out: list[Job] = []
        if self.budget()["reached"]:  # the mail stays where it is
            return out
        for conn in self.connectors:
            try:
                messages = conn.fetch(limit=limit)
                self.poll_status[conn.name] = {"ok": True, "at": utcnow().isoformat(), "found": len(messages)}
            except Exception as e:
                log.error("fetch from %s failed: %s", conn.name, e)
                self.poll_status[conn.name] = {"ok": False, "at": utcnow().isoformat(), "error": str(e)[:300]}
                continue
            for msg in messages:
                try:
                    jobs = self.process_message(msg)
                except Exception:
                    # Left unmarked, so the next poll tries it again.
                    log.exception("message %s from %s could not be processed", msg.message_id, conn.name)
                    continue
                out += jobs
                try:
                    # A message seen before (we stopped before marking it) gets its earlier outcome.
                    known = jobs or [j for a in msg.attachments for j in self.jobs.by_sha(a.sha256)]
                    conn.mark(msg.message_id, self._outcome(known))
                except Exception as e:
                    log.error("marking %s in %s failed: %s", msg.message_id, conn.name, e)
        return out

    @staticmethod
    def _outcome(jobs: list[Job]) -> Outcome:
        if not jobs or all(j.status == "ignored" for j in jobs):
            return "ignored"
        if any(j.status == "failed" for j in jobs):
            return "failed"
        if any(j.status in ("needs_review", "delivery_failed") for j in jobs):
            return "review"
        return "processed"

    # ------------------------------------------------------------------ upload queue

    def enqueue_files(self, files: list[tuple[str, bytes]], sender: str = "", subject: str = "", body: str = "",
                      source: str = "upload") -> str:
        """Store uploads and return at once; a worker processes them. Survives a restart."""
        atts = []
        for name, data in files:
            a = Attachment(filename=name, content_type=pdfu.guess_type(name), data=data)
            self.jobs.save_file(a.sha256, data, "upload")
            atts.append({"filename": name, "content_type": a.content_type, "sha256": a.sha256})
        return self.jobs.enqueue({"source": source, "sender": sender, "subject": subject or atts[0]["filename"],
                                  "body": body, "attachments": atts})

    def _day(self) -> str:
        return utcnow().astimezone(ZoneInfo(self.cfg.timezone)).date().isoformat()

    def budget(self) -> dict[str, Any]:
        """The day's model cost against agents.daily_limit_usd."""
        limit = self.cfg.agents.daily_limit_usd
        spent = self.purse.spent(self._day())
        return {"limit_usd": limit, "spent_usd": round(spent, 2), "reached": limit is not None and spent >= limit}

    def process_next(self) -> bool:
        """Process one queued upload or new reading. False when there is nothing to do."""
        if self.budget()["reached"]:
            return False
        p = self.jobs.claim_packet()
        if p is None:
            return False
        error = None
        if p.get("job_id"):
            try:
                error = self._reread(p["job_id"], p.get("actor") or "reviewer", p.get("document_type"))
            except Exception as e:
                log.exception("new reading of %s failed", p["job_id"])
                error = f"{type(e).__name__}: {e}"
                self._give_back(p["job_id"], error)
            self.jobs.finish_packet(p["id"], error)
            return True
        try:
            self.jobs.delete_unfinished(p["id"])
            atts = []
            for a in p["attachments"]:
                data = self.jobs.load_file(a["sha256"], "upload")
                if data is not None:
                    atts.append(Attachment(filename=a["filename"], content_type=a["content_type"], data=data))
            jobs = self.process_message(InboundMessage(
                source=p["source"], message_id=p["id"], sender=p["sender"], subject=p["subject"], body=p["body"],
                attachments=atts), packet_id=p["id"])
            if not jobs:
                same = [j for a in atts for j in self.jobs.by_sha(a.sha256)]
                error = (f"This file was already processed (document {same[0].id})" if same
                         else "This file type is not supported, or the image is too small to be a page")
        except Exception as e:
            log.exception("upload %s failed", p["id"])
            error = str(e)
        self.jobs.finish_packet(p["id"], error)
        return True

    # ------------------------------------------------------------------ messages

    def process_message(self, msg: InboundMessage, packet_id: str = "", reuse: Job | None = None) -> list[Job]:
        packet_id = packet_id or new_id()
        candidates = [a for a in msg.attachments if pdfu.is_supported(a)]
        if not candidates and self.cfg.email_body_documents and len(msg.body.strip()) > 20:
            from .office import text_to_pdf

            text = re.sub(r"<[^>]+>", " ", msg.body) if msg.body.lstrip().startswith("<") else msg.body
            candidates = [Attachment(filename="email body.pdf", content_type="application/pdf",
                                     data=text_to_pdf(msg.subject, text))]
        if not candidates:
            log.info("message %s has no documents attached; skipping", msg.message_id)
            return []
        fresh: list[Attachment] = []
        for att in candidates:
            if reuse is None and (self.jobs.seen(att.sha256) or att.sha256 in {f.sha256 for f in fresh}):
                log.info("attachment %s already processed; skipping", att.filename)
                continue
            fresh.append(att)

        jobs: list[Job] = []

        def new_job(att: Attachment) -> Job:
            nonlocal reuse
            j = self._new_job(msg, att, packet_id)
            if reuse is not None:
                j.id, j.created_at, reuse = reuse.id, reuse.created_at, None
            jobs.append(j)
            return j

        plain: list[tuple[Attachment, bytes, list[PageInfo]]] = []  # one document each: the classifier decides the type
        ready: list[tuple[Job, bytes]] = []
        for att in fresh:
            try:
                data = pdfu.to_pdf(att)
                n = pdfu.page_count(data)
                if n == 0:
                    raise ValueError("the file has no pages")
            except Exception as e:
                hint = "it is password-protected" if "password" in str(e).lower() or "decrypt" in str(e).lower() else str(e)
                self._fail(new_job(att), f"This file could not be opened: {hint}")
                continue
            self.jobs.save_file(att.sha256, data)
            if n > self.cfg.agents.max_pages:
                self._fail(new_job(att), f"This file has {n} pages; the limit is {self.cfg.agents.max_pages}")
                continue
            pages = pdfu.inspect_pages(data, self.cfg.agents.max_pages)
            if not (self.cfg.agents.split_documents and self.triage.needed(pages)):
                plain.append((att, data, []))
                continue
            try:
                with track_usage() as u:
                    pages = self.triage.run(data, pages, msg)
            except Exception as e:
                self._fail(new_job(att), str(e), e)
                continue
            groups = split_pages(pages)
            found = [(t, g) for t, g in groups if t is not None]
            if not found and any(p.document_type is None for p in pages):  # triage gave no usable answer
                plain.append((att, data, pages))
                continue
            if not found:
                j = new_job(att)
                j.pages = pages
                self._add_usage(j, u)
                self._ignore(j, {"is_target": False, "document_type": "none", "reason": "No page belongs to a configured document type"})
                continue
            used = {p.index for _, g in found for p in g}
            skipped = [p.index + 1 for p in pages if p.index not in used]
            for k, (t, g) in enumerate(found):
                j = new_job(att)
                j.document_type, j.pages = t, g
                j.classification = {"is_target": True, "document_type": t, "confidence": 1.0, "reason": "read page by page"}
                if len(found) > 1:
                    j.meta["part"] = {"number": k + 1, "of": len(found), "pages": [p.index + 1 for p in g]}
                if k == 0:
                    self._add_usage(j, u)
                    if skipped:
                        j.flags.append(Flag(code="pages_skipped", severity="info", agent="triage",
                                            message=f"Not part of any document we process: page {', '.join(map(str, skipped))}"))
                ready.append((j, data))

        if plain:
            ready += self._classify(msg, plain, new_job)

        # Read every document of the message, then check them together.
        for f in [self._pool.submit(self._read, j, data, msg) for j, data in ready]:
            f.result()
        read = [j for j, _ in ready if j.status != "failed"]
        for j in read:
            self._guard(j, lambda j=j: self._match(j))
        read = [j for j in read if j.status != "failed"]
        for j in read:
            self._guard(j, lambda j=j: self._validate(j, read))
        for j in read:
            if j.status != "failed":
                self._guard(j, lambda j=j: self._decide_and_export(j))
        return jobs

    def _classify(self, msg: InboundMessage, plain: list[tuple[Attachment, bytes, list[PageInfo]]], new_job: Callable) -> list[tuple[Job, bytes]]:
        ready = []
        try:
            with track_usage() as u:
                decisions = self.classifier.run(msg, [a for a, _, _ in plain], [d for _, d, _ in plain])
        except Exception as e:
            for att, _, _ in plain:
                self._fail(new_job(att), str(e), e)
            return []
        for i, ((att, data, pages), dec) in enumerate(zip(plain, decisions)):
            job = new_job(att)
            job.pages = pages
            job.classification = dec
            if i == 0:
                self._add_usage(job, u)
            if not dec.get("is_target") or dec.get("document_type") == "none":
                self._ignore(job, dec)
                continue
            job.document_type = dec["document_type"]
            if dec.get("confidence", 1.0) < 0.6:
                job.flags.append(Flag(code="uncertain_document_type", severity="warning", agent="classifier",
                                      message=f"Not sure this is a {job.document_type}: {dec.get('reason', '')}"))
            ready.append((job, data))
        return ready

    def process_file(self, path: Path, sender: str = "", subject: str = "", body: str = "") -> list[Job]:
        msg = InboundMessage(source="upload", message_id=path.name, sender=sender, subject=subject or path.name,
                             body=body, attachments=[Attachment.from_path(path)])
        return self.process_message(msg)

    def _new_job(self, msg: InboundMessage, att: Attachment, packet_id: str) -> Job:
        return Job(tenant=self.cfg.tenant, source=msg.source, message_id=msg.message_id, sender=msg.sender,
                   subject=msg.subject, attachment_name=att.filename, sha256=att.sha256, packet_id=packet_id,
                   meta={"received_at": msg.received_at.isoformat(), "email_body": msg.body[:4000]})

    def _fail(self, job: Job, error: str, exc: Exception | None = None) -> Job:
        job.status = "failed"
        job.error = error
        if isinstance(exc, LLMError) and exc.retryable:
            job.meta["retry"] = {"count": job.meta.get("retry", {}).get("count", 0) + 1, "at": utcnow().isoformat()}
        else:
            job.meta.pop("retry", None)
        self.jobs.save(job)
        self.jobs.event(job.id, "system", "failed", error)
        return job

    def _ignore(self, job: Job, decision: dict[str, Any]) -> None:
        job.status, job.classification = "ignored", decision
        self.jobs.save(job)
        self.jobs.event(job.id, "classifier", "ignored", decision)

    def _guard(self, job: Job, step: Callable[[], Any]) -> None:
        try:
            step()
        except Exception as e:
            log.exception("job %s failed", job.id)
            self._fail(job, str(e) if isinstance(e, LLMError) else f"{type(e).__name__}: {e}", e)

    def _add_usage(self, job: Job, usage: Any) -> None:
        self._spend(usage)
        new = usage.as_dict(self.cfg.agents.pricing)
        old = job.meta.get("llm_usage")
        if old:
            new = {k: (None if new[k] is None or old.get(k) is None else round(new[k] + old[k], 6)) for k in new}
        job.meta["llm_usage"] = new

    def _spend(self, usage: Any) -> None:
        cost = usage.cost(self.cfg.agents.pricing)
        if cost:
            self.purse.add_spend(self._day(), cost)

    # ------------------------------------------------------------------ documents

    def _read(self, job: Job, data: bytes, msg: InboundMessage, review: Review | None = None) -> None:
        """Extraction (and verification) of one document. Runs in a worker thread."""
        written = self.ctx.instructions()
        job.status = "processing"
        self.jobs.save(job)

        def work() -> None:
            dt = self.cfg.doc_type(job.document_type or "")
            if not job.pages:
                pages = pdfu.inspect_pages(data, self.cfg.agents.max_pages)
                if not self.cfg.agents.split_documents and self.triage.needed(pages):
                    pages = self.triage.run(data, pages, msg)
                job.pages = pages
            if any(not p.legible for p in job.pages if p.role == "order_content"):
                job.flags.append(Flag(code="illegible_pages", severity="warning", agent="triage",
                                      message="Some pages are hard to read; check the original"))
            clean = pdfu.clean_pdf(data, job.pages)
            doc, flags = self._cheaply(job, dt, data, clean, msg, written) if review is None else (None, [])
            if doc is None:
                doc, flags = self.extractor.run(dt, clean, msg, job.pages, written, review)
                job.meta.setdefault("reading", {})["by"] = "full"
            job.document = doc
            job.flags += flags
            self.ctx.hook("after_extraction", job, self.cfg)
            if self.verifier.needed(any(not p.has_text_layer for p in job.pages)):
                job.flags += self.verifier.run(dt, clean, msg, doc, self.validator.important_fields(dt), written)
            job.meta["instructions"] = written.versions
            job.original = doc.model_copy(deep=True)

        t0 = utcnow()
        part = reading_part.set((job.meta.get("part") or {}).get("number", 0))
        with track_usage() as u:
            self._guard(job, work)
        reading_part.reset(part)
        self._add_usage(job, u)
        job.meta["seconds"] = round((utcnow() - t0).total_seconds(), 1)
        if job.status != "failed":
            job.meta.pop("retry", None)
            self.jobs.event(job.id, "pipeline", "extracted", {"usage": job.meta["llm_usage"]})
        self.jobs.save(job)

    def _cheaply(self, job: Job, dt: DocumentType, data: bytes, clean: bytes, msg: InboundMessage,
                 written: Instructions) -> tuple[ExtractedDocument | None, list[Flag]]:
        """The document at a fraction of the cost, if that reading can be confirmed. Any trouble here means the full reading."""
        job.meta.pop("reading", None)
        if self.cfg.agents.reading != "economy":
            return None, []
        whole = not job.meta.get("part")  # data embedded in a file belongs to the file, not to one document split from it
        try:
            doc, info = self.reader.run(dt, clean, msg, job.pages, self.validator.important_fields(dt), source=data if whole else None, instructions=written)
        except Exception as e:  # noqa: BLE001
            log.warning("economy reading of %s failed: %s", job.id, e)
            doc, info = None, {"doubts": [f"error: {str(e)[:200]}"]}
        job.meta["reading"] = info
        # The small model remarks on much that needs no action, and code has checked the values: remarks are shown, not acted on.
        return doc, [Flag(code="extractor_note", severity="info", message=m, agent=self.reader.name) for m in info.pop("problems", []) if doc]

    def _match(self, job: Job) -> None:
        assert job.document is not None
        job.document.resolved = {}
        job.document.line_resolved = [{} for _ in job.document.lines]
        job.document.match_details = {}
        job.flags = [f for f in job.flags if f.agent != "matcher"]
        with track_usage() as u:
            job.flags += self.matcher.run(job.document, job_meta(job), job.overrides)
        if u.calls:
            self._add_usage(job, u)

    def _validate(self, job: Job, packet: list[Job]) -> None:
        assert job.document is not None
        others: dict[str, list[dict[str, Any]]] = {}
        for o in packet:
            if o.id != job.id and o.document and o.status not in ("rejected", "ignored", "failed"):
                others.setdefault(o.document_type or "", []).append(o.document.to_plain())
        job.flags = [f for f in job.flags if f.agent != "validator"]
        job.flags += self.validator.run(self.cfg.doc_type(job.document_type or ""), job.document, job_meta(job), others)
        self.ctx.hook("after_validation", job, self.cfg)

    def _decide_and_export(self, job: Job, force: bool = False, actor: str = "pipeline", ask: bool = False) -> Job:
        """`ask`: a person decides whatever the policy says."""
        policy = self.cfg.review
        with self._release_lock:
            if not force:
                # Another copy may have been released since validation ran.
                dup = self._duplicate_flags(job)
                job.flags += [f for f in dup if f.code not in {x.code for x in job.flags}]
            hold = ask or policy.approve_every_document or (job.has_errors and policy.on_error == "hold") or (job.has_warnings and policy.on_warning == "hold")
            if hold and not force:
                job.status = "needs_review"
                # What a person had to look at, kept for the dashboard after it is fixed.
                job.meta["held"] = sorted({*(job.meta.get("held") or []), *(f.code for f in job.flags if f.severity != "info")})
                self.jobs.save(job)
                self.jobs.event(job.id, actor, "held_for_review", {"flags": len(job.flags)})
                return job
            self.jobs.index_exported(job, self.duplicate_rules.get(job.document_type or "", []))
        return self._deliver(job, actor)

    def _duplicate_flags(self, job: Job) -> list[Flag]:
        assert job.document is not None
        ctx = {**job.document.to_plain(), "meta": job_meta(job), "packet": {}}
        return [f for r in self.cfg.rules if r.type == "duplicate" and r.level == "header"
                and (not r.document_types or job.document_type in r.document_types)
                for f in self.validator._apply(r, ctx, None, None)]

    def _deliver(self, job: Job, actor: str) -> Job:
        job.deliveries = self.exporter.run(job)
        failed = [d for d in job.deliveries if d.status == "failed"]
        job.outputs = [d.location for d in job.deliveries if d.status == "delivered" and d.location]
        job.status = "delivery_failed" if failed else "exported"
        for d in (job.document.match_details if job.document else {}).values():
            if d.get("learned_id") and not failed:
                self.jobs.used_learned(d["learned_id"])
        self.jobs.save(job)
        self.jobs.event(job.id, actor, "delivery_failed" if failed else "exported",
                        [d.model_dump(mode="json", exclude_none=True) for d in job.deliveries])
        return job

    # ------------------------------------------------------------------ review actions

    def _open(self, job_id: str, version: str | None = None) -> Job:
        job = self._require(job_id)
        if version and version != job.updated_at.isoformat():
            raise Conflict("Someone else changed this document while you had it open. Reload to see their changes.")
        return job

    def _editable(self, job: Job) -> None:
        if job.document is None:
            raise Conflict("Nothing has been read from this document yet")
        if job.status not in ("needs_review", "delivery_failed", "exported", "rejected"):
            raise Conflict(f"This document cannot be edited while it is {job.status}")
        made = next((d for d in job.deliveries if d.status == "delivered" and d.type in API_DESTINATIONS), None)
        if made:
            raise Conflict(f"{made.destination} {made.external_number or made.external_id or ''} already exists. "
                           "Change it there, so the two systems do not disagree.")

    def _recheck(self, job: Job, actor: str, action: str, detail: Any = None) -> Job:
        self._match(job)
        siblings = self.jobs.packet_jobs(job.packet_id)
        self._validate(job, siblings)
        job.corrections = changed_fields(job.original, job.document)
        job.status, job.deliveries, job.outputs, job.error = "needs_review", [], [], None
        self.jobs.save(job)
        self.jobs.event(job.id, actor, action, detail)
        for s in siblings:  # a correction here can settle a mismatch reported on its companion
            if s.id != job.id and s.status == "needs_review" and s.document:
                self._validate(s, [job if x.id == job.id else x for x in siblings])
                self.jobs.save(s)
        return job

    def update_document(self, job_id: str, document: dict[str, Any], actor: str = "reviewer", version: str | None = None) -> Job:
        """Apply a reviewer's corrections and re-run matching + validation."""
        with self._job_locks[job_id]:
            job = self._open(job_id, version)
            self._editable(job)
            assert job.document is not None
            allowed = {k: v for k, v in document.items() if k in ("header", "lines", "notes")}
            before = job.document
            n_lines = len(before.lines)
            job.document = ExtractedDocument.model_validate({**before.model_dump(), **allowed})
            if len(job.document.lines) != n_lines:  # line numbers moved: hand-picked line records no longer line up
                job.overrides = {k: v for k, v in job.overrides.items() if not k.startswith("lines[")}
            return self._recheck(job, actor, "edited", {"changed": changed_fields(before, job.document)})

    def find_matcher(self, job: Job, where: str) -> tuple[Matcher, int | None]:
        m = re.fullmatch(r"(?:lines\[(\d+)\]\.)?(\w+)", where)
        level = "line" if m and m.group(1) is not None else "header"
        if m:
            for x in self.cfg.reference.matchers:
                if x.name == m.group(2) and x.level == level:
                    i = int(m.group(1)) if m.group(1) is not None else None
                    if i is None or (job.document and i < len(job.document.lines)):
                        return x, i
        raise Conflict(f"There is nothing to match at {where!r}")

    def _match_context(self, job: Job, i: int | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
        assert job.document is not None
        ctx = {**job.document.to_plain(), "meta": job_meta(job)}
        return ctx, (ctx["lines"][i] if i is not None else None)

    def match_options(self, job_id: str, where: str, text: str = "") -> dict[str, Any]:
        """Records a reviewer can choose from, and what would be remembered."""
        job = self._require(job_id)
        if job.document is None:
            raise Conflict("Nothing has been read from this document yet")
        self.refs.ensure_fresh()
        m, i = self.find_matcher(job, where)
        ctx, line = self._match_context(job, i)
        strat = m.pick_strategy()
        scope = {c: v for c, p in strat.scope.items() if not is_empty(v := get_path(ctx, p, line))}
        rows = self.refs.search(strat.table, text, scope)
        if not text:  # start with the closest records
            seen = [c["record"] for c in job.document.match_details.get(where, {}).get("candidates", [])]
            close = [r for s in seen if (r := self._same_row(m, s))]
            rows = close + [r for r in rows if r not in close]
        out = {"rows": [{"id": row_identity(m, r), "record": {k: v for k, v in r.items() if not is_empty(v)}} for r in rows[:20]],
               "remember": None}
        s = alias_scope(m, ctx, line)
        field = next((f for f in m.alias_fields() if not is_empty(get_path(ctx, f, line))), None)
        if m.learn and s is not None and field:
            v = get_path(ctx, field, line)
            out["remember"] = {"field": field, "value": alias_value(v) if isinstance(v, dict) else str(v),
                               "for": ctx["resolved"].get("customer_name") if s else None}
        return out

    def _same_row(self, m: Matcher, record: dict[str, Any]) -> dict[str, Any] | None:
        c = self.matcher._known_row(m, {"table": m.pick_strategy().table, "row": row_identity(m, record)})
        return c.row if c else None

    def choose_match(self, job_id: str, where: str, record: dict[str, Any], remember: bool = False,
                     actor: str = "reviewer", version: str | None = None) -> Job:
        """A reviewer picks the ERP record; optionally remembered for next time."""
        with self._job_locks[job_id]:
            job = self._open(job_id, version)
            self._editable(job)
            self.refs.ensure_fresh()
            m, i = self.find_matcher(job, where)
            saved = {"table": m.pick_strategy().table, "row": row_identity(m, record), "by": actor}
            row = self._same_row(m, record)
            if row is None:
                raise Conflict("That record is not in the reference data any more")
            detail: dict[str, Any] = {"where": where, "record": saved["row"]}
            if remember:
                ctx, line = self._match_context(job, i)
                scope = alias_scope(m, ctx, line)
                field = next((f for f in m.alias_fields() if not is_empty(get_path(ctx, f, line))), None)
                if not m.learn or scope is None or field is None:
                    raise Conflict("This match cannot be remembered yet: match the customer first")
                v = get_path(ctx, field, line)
                shown = next((str(row[c]) for c in ("description", "name") if not is_empty(row.get(c))), "")
                detail["remembered"] = self.jobs.learn(m.name, field, alias_value(v), scope, {
                    **saved, "input": alias_value(v) if isinstance(v, dict) else str(v), "shown": shown, "job_id": job.id})
            job.overrides[where] = saved
            return self._recheck(job, actor, "matched_by_hand", detail)

    def approve(self, job_id: str, actor: str = "reviewer", accept_errors: bool = False, version: str | None = None) -> Job:
        with self._job_locks[job_id]:
            job = self._open(job_id, version)
            if job.document is None:
                raise Conflict("Nothing has been read from this document yet")
            if job.status == "exported":
                raise Conflict("This document was already exported")
            if job.status not in ("needs_review", "delivery_failed"):
                raise Conflict(f"This document cannot be approved while it is {job.status}")
            if job.has_errors and not accept_errors:
                n = sum(f.severity == "error" for f in job.flags)
                raise Conflict(f"{n} problem{'s' if n > 1 else ''} still open. Fix {'them' if n > 1 else 'it'}, or approve anyway.")
            if job.status == "delivery_failed":
                return self._deliver(job, actor)
            job.meta["approved_by"] = actor
            return self._decide_and_export(job, force=True, actor=actor)

    def reject(self, job_id: str, reason: str = "", actor: str = "reviewer", version: str | None = None) -> Job:
        with self._job_locks[job_id]:
            job = self._open(job_id, version)
            if job.status not in ("needs_review", "failed", "delivery_failed"):
                raise Conflict(f"This document cannot be rejected while it is {job.status}")
            if any(d.status == "delivered" and d.type in API_DESTINATIONS for d in job.deliveries):
                raise Conflict("Part of this document was already delivered; it cannot be rejected")
            job.status = "rejected"
            job.error = reason or None
            self.jobs.save(job)
            self.jobs.event(job.id, actor, "rejected", reason)
            return job

    def retry(self, job_id: str, actor: str = "reviewer") -> Job:
        """Read the document again from the stored original."""
        with self._job_locks[job_id]:
            job = self._require(job_id)
            if job.status not in ("failed", "needs_review", "ignored", "rejected"):
                raise Conflict(f"This document cannot be read again while it is {job.status}")
            data = self.jobs.load_file(job.sha256)
            if data is None:
                raise Conflict("The original file is no longer stored")
            msg = InboundMessage(source=job.source, message_id=job.message_id, sender=job.sender, subject=job.subject,
                                 body=job.meta.get("email_body", ""))
            self.jobs.event(job.id, actor, "read_again")
            if not job.document_type:  # it failed before we knew what it was
                att = Attachment(filename=job.attachment_name, content_type="application/pdf", data=data)
                count = job.meta.get("retry")
                jobs = self._reprocess(msg, att, job)
                if count and jobs[0].status == "failed" and jobs[0].meta.get("retry"):
                    jobs[0].meta["retry"]["count"] = count["count"] + 1
                    self.jobs.save(jobs[0])
                return jobs[0]
            job.flags = [f for f in job.flags if f.agent in ("triage", "classifier")]
            job.error, job.document, job.original, job.overrides, job.corrections = None, None, None, {}, []
            self._read(job, data, msg, *([Review(points=job.feedback)] if job.feedback else []))
            if job.status != "failed":
                self._guard(job, lambda: self._match(job))
            if job.status != "failed":
                self._guard(job, lambda: self._validate(job, self.jobs.packet_jobs(job.packet_id)))
            if job.status != "failed":
                self._guard(job, lambda: self._decide_and_export(job))
            return job

    # ------------------------------------------------------------------ feedback and new readings

    def ask_again(self, job_id: str, points: list[dict[str, Any]] | None = None, document_type: str | None = None,
                  actor: str = "reviewer", version: str | None = None) -> Job:
        """Queue a new reading, with what a person said about the last one. Returns at once."""
        with self._job_locks[job_id]:
            job = self._open(job_id, version)
            if job.status == "processing":
                raise Conflict("This document is being read right now")
            if job.document is not None:
                self._editable(job)
            if self.jobs.load_file(job.sha256) is None:
                raise Conflict("The original file is no longer stored, so it cannot be read again")
            if document_type and document_type not in {d.name for d in self.cfg.document_types}:
                raise Conflict(f"There is no document type {document_type!r}")
            said = [Feedback(text=p["text"].strip(), field=p.get("field") or None, by=actor) for p in points or [] if p["text"].strip()]
            for f in job.feedback:  # a point whose reading failed is asked again
                if f.status == "failed":
                    f.status, f.error = "waiting", None
            job.feedback += said
            job.meta["before_reread"] = job.status
            job.status = "processing"
            self.jobs.save(job)
            self.jobs.event(job.id, actor, "feedback" if said else "read_again", {"points": [f.text for f in said]} if said else None)
            self.jobs.enqueue({"job_id": job.id, "actor": actor, "document_type": document_type,
                               "attachments": [{"filename": job.attachment_name, "sha256": job.sha256}]})
            return job

    def _give_back(self, job_id: str, error: str) -> None:
        with self._job_locks[job_id]:
            job = self.jobs.get(job_id)
            if job and job.status == "processing":
                job.end_reread(error)
                self.jobs.save(job)
                self.jobs.event(job.id, "system", "reread_failed", error)

    def _reread(self, job_id: str, actor: str, document_type: str | None) -> str | None:
        """Read a document again. If that fails, the earlier reading stays. Returns the error, if any."""
        with self._job_locks[job_id]:
            before = self.jobs.get(job_id)
            if before is None or before.status != "processing":
                return None  # settled by an earlier attempt, or deleted meanwhile
            if not (document_type or before.document_type):  # we never knew what it was: from the beginning
                before.status = before.meta.pop("before_reread", None) or "failed"
                self.jobs.save(before)
                return self.retry(job_id, actor=actor).error
            data = self.jobs.load_file(before.sha256)
            if data is None:
                self._give_back(job_id, "The original file is no longer stored")
                return "The original file is no longer stored"
            job = before.model_copy(deep=True)
            if document_type and document_type != job.document_type:
                job.document_type = document_type
                job.classification = {"is_target": True, "document_type": document_type, "confidence": 1.0, "reason": f"chosen by {actor}"}
            same_type = job.document_type == before.document_type
            earlier = before.document if same_type else None
            typed = self._typed_in(before) if same_type else {}
            # Every point made on this document counts, so a second round does not undo the first. A value a person typed
            # stays, unless a new point is about that very field.
            new = [f for f in job.feedback if f.status == "waiting"]
            about = {f.field for f in new}
            typed = {k: v for k, v in typed.items() if k not in about}
            review = Review(points=job.feedback, previous=earlier, confirmed=typed) if job.feedback or typed else None
            job.flags = [f for f in job.flags if f.agent in ("triage", "classifier") and f.code != "uncertain_document_type"]
            job.error, job.document, job.original, job.corrections = None, None, None, []
            msg = InboundMessage(source=job.source, message_id=job.message_id, sender=job.sender, subject=job.subject,
                                 body=job.meta.get("email_body", ""))
            self._read(job, data, msg, review)
            for step in (lambda: self._keep_typed(job, earlier, typed), lambda: self._match(job),
                         lambda: self._validate(job, self.jobs.packet_jobs(job.packet_id))):
                if job.status != "failed":
                    self._guard(job, step)
            if job.status == "failed":
                error = job.error or "The reading failed"
                usage = job.meta.get("llm_usage")
                before.meta["llm_usage"] = usage
                before.end_reread(error)
                self.jobs.save(before)
                self.jobs.event(job.id, "system", "reread_failed", error)
                return error
            changes = changed_values(earlier, job.document)
            for f in new:
                f.status, f.error, f.changes = "done", None, changes
            job.meta["last_reading"] = {"at": utcnow().isoformat(), "by": actor, "changes": changes}
            job.meta.pop("before_reread", None)
            job.deliveries, job.outputs = [], []
            self._decide_and_export(job, ask=True)
            return None

    @staticmethod
    def _typed_in(job: Job) -> dict[str, Any]:
        """Values a person entered by hand: path -> value. Not when lines were added or removed: the paths moved."""
        if job.document is None or "lines" in job.corrections:
            return {}
        plain = job.document.to_plain()
        out = {}
        for path in job.corrections:
            m = re.fullmatch(r"lines\[(\d+)\]\.(\w+)", path)
            out[path] = plain["lines"][int(m[1])].get(m[2]) if m else plain["header"].get(path.removeprefix("header."))
        return out

    @staticmethod
    def _keep_typed(job: Job, earlier: ExtractedDocument | None, typed: dict[str, Any]) -> None:
        doc = job.document
        assert doc is not None
        same_lines = earlier is not None and len(earlier.lines) == len(doc.lines)
        for path, value in typed.items():
            m = re.fullmatch(r"lines\[(\d+)\]\.(\w+)", path)
            row, name = (doc.lines[int(m[1])] if same_lines else None, m[2]) if m else (doc.header, path.removeprefix("header."))
            if row is not None and name in row:
                row[name] = FieldValue(value=value, confidence=1.0)
        if not same_lines:
            job.overrides = {k: v for k, v in job.overrides.items() if not k.startswith("lines[")}
        job.corrections = changed_fields(job.original, doc)

    def outdated(self) -> list[Job]:
        """Documents waiting for a person that were read before the instructions were last changed."""
        now = self.jobs.instructions().versions
        return [j for j in self.jobs.list("needs_review", 500) if j.document and (j.meta.get("instructions") or {}) != now]

    def _reprocess(self, msg: InboundMessage, att: Attachment, job: Job) -> list[Job]:
        # The stored file is the converted PDF; keep the original's hash so duplicates are still recognised.
        sha = job.sha256

        class Stored(Attachment):
            @property
            def sha256(self) -> str:
                return sha

        msg.attachments = [Stored(**att.model_dump())]
        return self.process_message(msg, packet_id=job.packet_id, reuse=job)

    def _require(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    # ------------------------------------------------------------------ maintenance

    def retry_due(self, now: datetime | None = None) -> int:
        """Try again what failed for a temporary reason (ERP or model provider unavailable)."""
        now = now or utcnow()
        n = 0
        for job in self.jobs.list("delivery_failed", 500):
            bad = [d for d in job.deliveries if d.status == "failed"]
            if bad and all(d.retryable for d in bad):
                tries = max(d.attempts for d in bad)
                last = max(d.at for d in bad if d.at)
                if tries <= len(RETRY_MINUTES) and now >= last + timedelta(minutes=RETRY_MINUTES[tries - 1]):
                    with self._job_locks[job.id]:
                        fresh = self.jobs.get(job.id)
                        if fresh and fresh.status == "delivery_failed":
                            self._deliver(fresh, "automatic retry")
                            n += 1
        for job in self.jobs.list("failed", 500) if not self.budget()["reached"] else []:
            r = job.meta.get("retry")
            if r and r["count"] <= len(RETRY_MINUTES) and now >= datetime.fromisoformat(r["at"]) + timedelta(
                    minutes=RETRY_MINUTES[r["count"] - 1]):
                self.retry(job.id, actor="automatic retry")
                n += 1
        return n

    def learn_forms(self) -> None:
        """Bring the learned forms up to date with what was released since. Does nothing when nothing changed."""
        if self.cfg.agents.reading == "economy":
            for dt in self.cfg.document_types:
                self.reader.refresh(dt)

    def cleanup(self, now: datetime | None = None) -> dict[str, int]:
        """Apply the retention policy (storage.keep_documents_days / keep_data_days)."""
        now = now or utcnow()
        s = self.cfg.storage
        ago = lambda d: now - timedelta(days=d) if d is not None else None  # noqa: E731
        out = self.jobs.purge(ago(s.keep_documents_days), ago(s.keep_data_days))
        if any(out.values()):
            log.info("retention: %s", out)
        self.jobs.set_meta("last_cleanup", now.isoformat())
        return out


class Runner:
    """Background threads for a running server: uploads, inbox polling, retries, retention."""

    def __init__(self, pipeline: Pipeline, poll: bool = False):
        self.p = pipeline
        self.poll = poll
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        if self.p.jobs.is_sqlite:  # one process owns a SQLite store, so anything 'processing' was cut off
            self.p.jobs.requeue_interrupted()
            self.p.jobs.fail_stale()
        n = max(1, min(self.p.cfg.workers, 4))
        loops = [(f"upload-{i}", self._uploads) for i in range(n)] + [("maintenance", self._maintenance)]
        if self.poll and self.p.connectors:
            loops.append(("poller", self._poll))
        for name, fn in loops:
            t = threading.Thread(target=fn, daemon=True, name=name)
            t.start()
            self.threads.append(t)

    def notify(self) -> None:
        self.wake.set()

    def _uploads(self) -> None:
        while not self.stop.is_set():
            try:
                if self.p.process_next():
                    continue
            except Exception:
                log.exception("upload worker error")
            self.wake.wait(2)
            self.wake.clear()

    def _poll(self) -> None:
        while not self.stop.is_set():
            try:
                self.p.poll_once()
            except Exception:
                log.exception("poll failed")
            self.stop.wait(self.p.cfg.poll_interval_seconds)

    def _maintenance(self) -> None:
        while not self.stop.is_set():
            try:
                self.p.retry_due()
                self.p.learn_forms()
                last = self.p.jobs.get_meta("last_cleanup")
                if not last or utcnow() - datetime.fromisoformat(last) > timedelta(hours=12):
                    self.p.cleanup()
            except Exception:
                log.exception("maintenance error")
            self.stop.wait(60)

    def shutdown(self) -> None:
        self.stop.set()
        self.wake.set()
