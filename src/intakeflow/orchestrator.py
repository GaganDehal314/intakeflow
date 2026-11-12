"""Orchestrator: runs the agent pipeline for every inbound document.

    connector.fetch ──► ClassifierAgent ──► (per target attachment)
        normalize to PDF ─► TriageAgent (scans / multi-page) ─► clean PDF
        ─► ExtractionAgent ─► MatchingAgent ─► ValidationAgent
        ─► review policy ─► ExportAgent  (or hold in review queue)
    connector.mark(outcome)

The flow itself is plain code: each agent has one job and a typed contract,
which keeps behaviour predictable, testable and cheap. Model judgement is used
only where it adds value (reading documents, choosing between candidates).
"""

from __future__ import annotations

import logging
import re
import traceback
from pathlib import Path
from typing import Any

from . import pdf as pdfu
from .agents import (
    AgentContext,
    ClassifierAgent,
    ExportAgent,
    ExtractionAgent,
    MatchingAgent,
    TriageAgent,
    ValidationAgent,
)
from .config import TenantConfig
from .connectors import Connector, Outcome, build_connectors
from .llm import LLM, Usage, build_llm
from .models import ExtractedDocument, Flag, InboundMessage, Job
from .reference import ReferenceStore
from .store import JobStore

log = logging.getLogger(__name__)


def job_meta(job: Job) -> dict[str, Any]:
    m = re.search(r"@([A-Za-z0-9.-]+)", job.sender or "")
    return {**job.meta, "sender": job.sender, "sender_domain": m.group(1).lower() if m else "",
            "subject": job.subject, "attachment": job.attachment_name, "document_type": job.document_type}


class Pipeline:
    def __init__(
        self,
        cfg: TenantConfig,
        llm: LLM | None = None,
        jobs: JobStore | None = None,
        connectors: list[Connector] | None = None,
        record: bool = False,
    ):
        self.cfg = cfg
        data_dir = cfg.resolve_path(cfg.storage.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.jobs = jobs or JobStore(data_dir)
        self.llm = llm or build_llm(cfg.agents, data_dir, record=record)
        self.refs = ReferenceStore(cfg)
        self.ctx = AgentContext(cfg=cfg, llm=self.llm, refs=self.refs, already_exported=self.jobs.already_exported)
        self.ctx.load_plugins()
        self.connectors = connectors if connectors is not None else build_connectors(cfg)
        self.classifier = ClassifierAgent(self.ctx)
        self.triage = TriageAgent(self.ctx)
        self.extractor = ExtractionAgent(self.ctx)
        self.matcher = MatchingAgent(self.ctx)
        self.validator = ValidationAgent(self.ctx)
        self.exporter = ExportAgent(self.ctx)

    # ------------------------------------------------------------------ polling

    def poll_once(self, limit: int = 50) -> list[Job]:
        out: list[Job] = []
        for conn in self.connectors:
            try:
                messages = conn.fetch(limit=limit)
            except Exception as e:
                log.error("fetch from %s failed: %s", conn.name, e)
                continue
            for msg in messages:
                jobs = self.process_message(msg)
                out += jobs
                try:
                    conn.mark(msg.message_id, self._outcome(jobs))
                except Exception as e:
                    log.error("marking %s in %s failed: %s", msg.message_id, conn.name, e)
        return out

    @staticmethod
    def _outcome(jobs: list[Job]) -> Outcome:
        if not jobs or all(j.status == "ignored" for j in jobs):
            return "ignored"
        if any(j.status == "failed" for j in jobs):
            return "failed"
        if any(j.status == "needs_review" for j in jobs):
            return "review"
        return "processed"

    # ------------------------------------------------------------------ messages

    def process_message(self, msg: InboundMessage) -> list[Job]:
        candidates = [a for a in msg.attachments if pdfu.is_supported(a)]
        if not candidates:
            log.info("message %s has no PDF/image attachments; skipping", msg.message_id)
            return []
        fresh, jobs = [], []
        for att in candidates:
            if self.jobs.seen(att.sha256):
                log.info("attachment %s already processed; skipping", att.filename)
                continue
            fresh.append(att)
        if not fresh:
            return []

        pdfs: list[bytes] = []
        usable = []
        for att in fresh:
            try:
                pdfs.append(pdfu.to_pdf(att))
                usable.append(att)
            except Exception as e:
                job = self._new_job(msg, att)
                self._fail(job, f"could not open attachment: {e}")
                jobs.append(job)
        if not usable:
            return jobs

        self.llm.usage = Usage()  # per-message usage accounting
        try:
            decisions = self.classifier.run(msg, usable, pdfs)
        except Exception as e:
            decisions = [{"is_target": True, "document_type": self.cfg.document_types[0].name, "confidence": 0.0,
                          "reason": f"classifier failed: {e}"} for _ in usable]

        for att, data, dec in zip(usable, pdfs, decisions):
            job = self._new_job(msg, att)
            job.classification = dec
            self.jobs.save_file(att.sha256, data)
            if not dec.get("is_target") or dec.get("document_type") == "none":
                job.status = "ignored"
                self.jobs.save(job)
                self.jobs.event(job.id, "classifier", "ignored", dec)
                jobs.append(job)
                continue
            job.document_type = dec["document_type"]
            if dec.get("confidence", 1.0) < 0.6:
                job.flags.append(Flag(code="uncertain_document_type", severity="warning", agent="classifier",
                                      message=f"Not sure this is a {job.document_type}: {dec.get('reason', '')}"))
            jobs.append(self.process_document(job, data, msg))
        return jobs

    def process_file(self, path: Path, sender: str = "", subject: str = "", body: str = "") -> list[Job]:
        from .models import Attachment

        att = Attachment(filename=path.name, content_type=pdfu.guess_type(path.name), data=path.read_bytes())
        msg = InboundMessage(source="upload", message_id=path.name, sender=sender, subject=subject or path.name,
                             body=body, attachments=[att])
        return self.process_message(msg)

    def _new_job(self, msg: InboundMessage, att: Any) -> Job:
        job = Job(tenant=self.cfg.tenant, source=msg.source, message_id=msg.message_id, sender=msg.sender,
                  subject=msg.subject, attachment_name=att.filename, sha256=att.sha256,
                  meta={"received_at": msg.received_at.isoformat(), "email_body": msg.body[:4000]})
        self.jobs.save(job)
        return job

    def _fail(self, job: Job, error: str) -> Job:
        job.status = "failed"
        job.error = error
        self.jobs.save(job)
        self.jobs.event(job.id, "system", "failed", error)
        return job

    # ------------------------------------------------------------------ documents

    def process_document(self, job: Job, data: bytes, msg: InboundMessage) -> Job:
        job.status = "processing"
        self.jobs.save(job)
        try:
            dt = self.cfg.doc_type(job.document_type or "")
            n = pdfu.page_count(data)
            if n > self.cfg.agents.max_pages:
                return self._fail(job, f"document has {n} pages (limit {self.cfg.agents.max_pages})")

            # 1. page triage (rotation, cover sheets, T&C pages)
            pages = pdfu.inspect_pages(data, self.cfg.agents.max_pages)
            if self.triage.needed(pages):
                pages = self.triage.run(data, pages)
                if any(not p.legible for p in pages if p.role == "order_content"):
                    job.flags.append(Flag(code="illegible_pages", severity="warning", agent="triage",
                                          message="Some pages are hard to read; check the original"))
            job.pages = pages
            clean = pdfu.clean_pdf(data, pages)

            # 2. extraction
            doc, flags = self.extractor.run(dt, clean, msg, pages)
            job.document = doc
            job.flags += flags
            self.ctx.hook("after_extraction", job, self.cfg)

            # 3+4. reference matching and validation
            self._match_and_validate(job)
            self.jobs.event(job.id, "pipeline", "extracted", {"usage": self.llm.usage.as_dict()})
            job.meta["llm_usage"] = self.llm.usage.as_dict()

            # 5. review policy -> export or hold
            return self._decide_and_export(job)
        except Exception as e:
            log.exception("job %s failed", job.id)
            return self._fail(job, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}")

    def _match_and_validate(self, job: Job) -> None:
        assert job.document is not None
        dt = self.cfg.doc_type(job.document_type or "")
        meta = job_meta(job)
        job.document.resolved = {}
        job.document.line_resolved = [{} for _ in job.document.lines]
        job.flags = [f for f in job.flags if f.agent not in ("matcher", "validator")]
        job.flags += self.matcher.run(job.document, meta)
        job.flags += self.validator.run(dt, job.document, meta)
        self.ctx.hook("after_validation", job, self.cfg)

    def _decide_and_export(self, job: Job, force: bool = False, actor: str = "pipeline") -> Job:
        policy = self.cfg.review
        hold = (job.has_errors and policy.on_error == "hold") or (job.has_warnings and policy.on_warning == "hold")
        if hold and not force:
            job.status = "needs_review"
            self.jobs.save(job)
            self.jobs.event(job.id, actor, "held_for_review", {"flags": len(job.flags)})
            return job
        job.status = "exported"
        job.outputs = self.exporter.run(job)
        self.jobs.save(job)
        self.jobs.event(job.id, actor, "exported", job.outputs)
        return job

    # ------------------------------------------------------------------ review actions

    def update_document(self, job_id: str, document: dict[str, Any], actor: str = "reviewer") -> Job:
        """Apply a reviewer's corrections and re-run matching + validation."""
        job = self._require(job_id)
        job.document = ExtractedDocument.model_validate({**(job.document.model_dump() if job.document else {}), **document})
        self._match_and_validate(job)
        job.status = "needs_review"
        self.jobs.save(job)
        self.jobs.event(job.id, actor, "edited")
        return job

    def approve(self, job_id: str, actor: str = "reviewer") -> Job:
        job = self._require(job_id)
        if job.document is None:
            raise ValueError("job has no extracted document")
        return self._decide_and_export(job, force=True, actor=actor)

    def reject(self, job_id: str, reason: str = "", actor: str = "reviewer") -> Job:
        job = self._require(job_id)
        job.status = "rejected"
        job.error = reason or None
        self.jobs.save(job)
        self.jobs.event(job.id, actor, "rejected", reason)
        return job

    def retry(self, job_id: str) -> Job:
        job = self._require(job_id)
        data = self.jobs.load_file(job.sha256)
        if data is None:
            raise ValueError("original file is no longer stored")
        msg = InboundMessage(source=job.source, message_id=job.message_id, sender=job.sender, subject=job.subject,
                             body=job.meta.get("email_body", ""))
        job.flags, job.error, job.document = [], None, None
        job.document_type = job.document_type or self.cfg.document_types[0].name
        return self.process_document(job, data, msg)

    def _require(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job
