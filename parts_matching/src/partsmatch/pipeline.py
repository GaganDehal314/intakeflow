"""IntakeFlow's pipeline with the parts workflow in it.

Beside the matching agent it adds: spreadsheets read by code, a check of the numbers against the page, the memory of
confirmed matches, and the steps by which a reviewer's instruction comes into force.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from pathlib import Path
from typing import Any

from intakeflow import pdf as pdfu
from intakeflow.config import DocumentType, TenantConfig
from intakeflow.instructions import Instructions
from intakeflow.llm import LLMError
from intakeflow.models import Attachment, ExtractedDocument, Flag, InboundMessage, Job, get_path, is_empty, new_id, utcnow
from intakeflow.orchestrator import Conflict, Pipeline

from .agent import ITEM, PartsMatchingAgent, request, said
from .catalog import code
from .feedback import Instruction, Memory, check_effects, suggest, trial, understand, values_in_use
from .settings import PartsSettings, load_settings
from .sheets import SheetDocument, kind_of, open_sheets, read_sheets, to_document

log = logging.getLogger(__name__)
SHEET = "sheet"  # the kind under which the original spreadsheet is stored


def _refuse_printed_quantities(cfg: TenantConfig) -> None:
    """An ERP that is sent the 2 of "2 boxes of 100" as a quantity ships 2 pieces. IntakeFlow's own presets do that."""
    for kind, out in cfg.outputs.items():
        for d in out.destinations:
            if d.body and re.search(r"\$line\.(quantity|uom)\b", json.dumps(d.body)):
                raise ValueError(f"outputs.{kind}: {d.name or d.type} sends $line.quantity, which is the number as printed. Send $line.resolved.base_quantity and "
                                 "$line.resolved.base_unit, as the files in the company's erp folder do")


class PartsPipeline(Pipeline):
    def __init__(self, cfg: TenantConfig, settings: PartsSettings | None = None, **kw: Any):
        _refuse_printed_quantities(cfg)
        super().__init__(cfg, **kw)
        self.settings = settings or load_settings(Path(cfg.base_dir))
        self.memory = Memory(self.jobs.engine)
        self.parts = PartsMatchingAgent(self.ctx, self.settings, self.memory)
        self.matcher = self.parts

    # ------------------------------------------------------------------ spreadsheets

    def _sheet(self, att: Attachment, msg: InboundMessage) -> tuple[SheetDocument, str] | None:
        if not self.settings.read_sheets or not re.search(r"\.(xlsx|csv)$", att.filename, re.I):
            return None
        try:
            doc = read_sheets(open_sheets(att.data, att.filename))
        except Exception as e:  # noqa: BLE001  damaged or protected: the normal way reports it
            log.info("%s is not read by code: %s", att.filename, e)
            return None
        if doc is None:
            return None
        s = self.settings
        kind = kind_of(doc, msg.subject, msg.body, att.filename, self._from_supplier(msg.sender), s.quotes[0], s.orders[0], s.supplier_quotes[0])
        return (doc, kind) if kind in {d.name for d in self.cfg.document_types} else None

    def _from_supplier(self, sender: str) -> bool:
        m = re.search(r"@([A-Za-z0-9.-]+)", sender or "")
        if not m or "suppliers" not in self.cfg.reference.tables:
            return False
        self.refs.ensure_fresh()
        return bool(self.refs.lookup("suppliers", "email_domain", m[1]))

    def process_message(self, msg: InboundMessage, packet_id: str = "", reuse: Job | None = None) -> list[Job]:
        packet_id = packet_id or new_id()
        jobs: list[Job] = []
        rest = []
        for att in msg.attachments:
            got = self._sheet(att, msg) if reuse is None else None
            if got is None:
                rest.append(att)
            elif self.jobs.seen(att.sha256):
                log.info("attachment %s already processed; skipping", att.filename)
            else:
                jobs.append(self._sheet_job(att, msg, packet_id, got[1]))
        if rest or not msg.attachments:
            jobs += super().process_message(msg.model_copy(update={"attachments": rest}), packet_id, reuse)
        return jobs

    def _sheet_job(self, att: Attachment, msg: InboundMessage, packet_id: str, kind: str) -> Job:
        job = self._new_job(msg, att, packet_id)
        job.document_type = kind
        job.classification = {"is_target": True, "document_type": kind, "confidence": 1.0, "reason": "spreadsheet read by code"}
        self.jobs.save_file(att.sha256, att.data, SHEET)
        try:
            data = picture(att)
            self.jobs.save_file(att.sha256, data)
        except Exception as e:  # noqa: BLE001
            return self._fail(job, f"This file could not be opened: {e}")
        self._read(job, data, msg)
        for step in (self._match, lambda j: self._validate(j, [j]), self._decide_and_export):
            if job.status != "failed":
                self._guard(job, lambda step=step: step(job))
        return job

    def _cheaply(self, job: Job, dt: DocumentType, data: bytes, clean: bytes, msg: InboundMessage,
                 written: Instructions) -> tuple[ExtractedDocument | None, list[Flag]]:
        original = self.jobs.load_file(job.sha256, SHEET)
        if original is not None and (doc := read_sheets(open_sheets(original, job.attachment_name))):
            job.meta["reading"] = {"by": "spreadsheet"}
            flags = [Flag(code="sheet_check", severity="warning", message=text[:1].upper() + text[1:], field=where, agent="sheets") for text, where in doc.problems]
            return to_document(doc, dt), flags
        return super()._cheaply(job, dt, data, clean, msg, written)

    # ------------------------------------------------------------------ the numbers against the page

    def _match(self, job: Job) -> None:
        super()._match(job)
        if self.settings.check_source and job.document and job.original and (job.meta.get("reading") or {}).get("by") != "spreadsheet":
            job.flags += self._not_on_the_page(job)

    def _not_on_the_page(self, job: Job) -> list[Flag]:
        """Numbers a model read must be printed on the document. Works where the pages have text; scans get a second reading instead."""
        pages = [p.index for p in job.pages if p.role == "order_content"]
        if not pages or any(not p.has_text_layer for p in job.pages if p.index in pages) or job.original is None:
            return []
        pdf = self.jobs.load_file(job.sha256)
        if pdf is None:
            return []
        texts = pdfu.page_texts(pdf, self.cfg.agents.max_pages)
        text = "\n".join(texts[i] for i in pages if i < len(texts))
        return missing_on_page(job.original, job.document or job.original, text)

    # ------------------------------------------------------------------ what people confirm

    def approve(self, job_id: str, actor: str = "reviewer", accept_errors: bool = False, version: str | None = None) -> Job:
        job = super().approve(job_id, actor, accept_errors, version)
        if job.document and job.status in ("exported", "delivery_failed"):
            for i, r in self._requests(job):
                if number := job.document.line_resolved[i].get("item_number"):
                    self.memory.confirm(r, str(number), actor, f"{job.id}:{i}")
        return job

    def _requests(self, job: Job) -> list[tuple[int, Any]]:
        assert job.document is not None
        party = str(job.document.resolved.get("party_id") or "")
        lines = job.document.to_plain()["lines"]
        return [(i, request(ln, party, job.document_type in self.settings.supplier_quotes)) for i, ln in enumerate(lines)]

    def _match_context(self, job: Job, i: int | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
        ctx, line = super()._match_context(job, i)
        return ctx, ({**line, "said": said(line)} if line is not None else None)

    def cleanup(self, now: Any = None) -> dict[str, int]:
        days = self.cfg.storage.keep_data_days
        if days is not None:
            self.memory.forget_before((now or utcnow()), days)
        return super().cleanup(now)

    # ------------------------------------------------------------------ instructions

    def _case(self, job_id: str, line: int) -> tuple[Job, dict[str, Any], dict[str, Any]]:
        job = self._require(job_id)
        if job.document is None or not 0 <= line < len(job.document.lines):
            raise Conflict("There is no such line")
        return job, job.document.to_plain()["lines"][line], job.document.match_details.get(f"lines[{line}].{ITEM}", {})

    def _family(self, item: str, detail: dict[str, Any]) -> str:
        it = self.parts.matcher.catalog.items.get(item)
        fam = (it.part.family if it else None) or (detail.get("understood") or {}).get("family_id")
        if not fam:
            raise Conflict("This kind of product has no instruction sheet yet. Add a family file first (docs/FAMILIES.md).")
        return str(fam)

    def propose(self, job_id: str, line: int, text: str, item: str = "", one_customer: bool = False, actor: str = "reviewer", effects: list[dict[str, Any]] | None = None) -> Instruction:
        """A reviewer's sentence, understood and tried out, but not in force yet."""
        job, ln, detail = self._case(job_id, line)
        text = text.strip()
        if len(text) < 5:
            raise Conflict("Write the instruction as a sentence.")
        item = item or str(ln["resolved"].get("item_number") or "")
        party = str(job.document.resolved.get("party_id") or "") if job.document else ""
        if one_customer and not party:
            raise Conflict("Match the customer first, then the instruction can be kept to them.")
        r = request(ln, party, False)
        i = Instruction(text=text, family=self._family(item, detail), customer=party if one_customer else "", by=actor,
                        example={"text": r.description, "customer": party, "our_number": r.our_number, "their_number": r.their_number, "maker": r.maker, "maker_number": r.maker_number, "item": item, "job_id": job_id, "line": line})
        m = self.parts.matcher
        try:
            if effects is None:
                understand(self.llm, self.cfg.agents.matcher, m.catalog, i)
            else:
                i.effects, i.understood = effects, text
                check_effects(m.catalog.book.families[i.family], values_in_use(m.catalog, i.family), effects)
        except ValueError as e:
            raise Conflict(str(e)) from e
        except LLMError as e:
            raise Conflict("The instruction could not be read just now. Try again in a minute.") from e
        self._try(i)
        self.memory.save(i)
        self.jobs.event(job_id, actor, "instruction_written", {"id": i.id, "line": line + 1, "text": text})
        return i

    def _try(self, i: Instruction) -> None:
        base = self.parts.base
        active = [x for x in self.memory.all("active") if x.id != i.id]
        i.report = trial(self.parts.matcher, base.book, active, i, self.memory.confirmed())

    def suggestion(self, job_id: str, line: int, item: str) -> dict[str, Any] | None:
        job, ln, _ = self._case(job_id, line)
        return suggest(self.parts.matcher.catalog, str(ln.get("description") or ""), item, str(job.document.resolved.get("party_id") or "") if job.document else "")

    def switch(self, iid: str, on: bool, actor: str = "reviewer") -> tuple[Instruction, int]:
        """Puts an instruction into force or takes it out. Waiting documents are matched again; returns how many changed."""
        i = self.memory.get(iid)
        if i is None:
            raise KeyError(iid)
        if on:
            self._try(i)  # matches may have been confirmed since it was written
            if not i.report["ok"]:
                self.memory.save(i)
                n = len(i.report["breaks"])
                raise Conflict(f"This instruction would turn {n} confirmed match{'es' if n != 1 else ''} into another item. Word it more narrowly, or keep it to one customer." if n
                               else "With this instruction the line would go to a different item than the one you chose.")
        i.status = "active" if on else "off"
        i.report["switched_by"], i.report["switched_at"] = actor, utcnow().isoformat()
        self.memory.save(i)
        return i, self._waiting_again(i, actor)

    def _waiting_again(self, i: Instruction, actor: str) -> int:
        changed = 0
        for j in self.jobs.list("needs_review", 200):
            with self._job_locks[j.id]:
                job = self.jobs.get(j.id)
                if job is None or job.status != "needs_review" or job.document is None:
                    continue
                here = [d for w, d in job.document.match_details.items() if w.endswith(f".{ITEM}") and ((d.get("understood") or {}).get("family_id") == i.family or d.get("decision") == "none")]
                if not here or (i.customer and i.customer != job.document.resolved.get("party_id")):
                    continue
                before = [x.get("match") for x in job.document.line_resolved], [x.get("item_number") for x in job.document.line_resolved]
                self._recheck(job, actor, "matched_again", {"instruction": i.text})
                changed += before != ([x.get("match") for x in job.document.line_resolved], [x.get("item_number") for x in job.document.line_resolved])
        return changed


def picture(att: Attachment) -> bytes:
    """The spreadsheet as pages for people to look at. The values come from the cells, so a very long list may be shown in part."""
    try:
        return pdfu.to_pdf(att)
    except ValueError as e:
        if "too large" not in str(e):
            raise
    buf = io.StringIO()
    rows = [r for sh in open_sheets(att.data, att.filename) for r in sh.rows if any(v not in (None, "") for v in r)]
    csv.writer(buf).writerows([["" if v is None else v for v in r[:30]] for r in rows[:500]] + [[f"... and {len(rows) - 500} more rows, all of them read"]])
    return pdfu.to_pdf(Attachment(filename="view.csv", content_type="text/csv", data=buf.getvalue().encode()))


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip("0").rstrip(".") if "." in n else n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def missing_on_page(first: ExtractedDocument, now: ExtractedDocument, text: str) -> list[Flag]:
    """Part numbers, sizes and quantities that the pages do not show. Values a person has corrected since are left alone."""
    page = code(text)
    numbers = _numbers(text)
    out = []
    for i, ln in enumerate(first.lines[: len(now.lines)]):
        for f in ("our_part_number", "their_part_number", "maker_part_number", "description", "quantity"):
            fv = ln.get(f)
            if fv is None or is_empty(fv.value) or get_path({"l": now.lines[i]}, f"l.{f}.value") != fv.value:
                continue
            if f == "quantity":
                q = f"{float(fv.value):.6f}".rstrip("0").rstrip(".") if isinstance(fv.value, (int, float)) else str(fv.value)
                gone = [] if q in numbers else [q]
            elif f == "description":
                gone = [w for w in str(fv.value).split() if re.search(r"\d", w) and code(w) not in page]
            else:
                gone = [] if code(fv.value) in page else [str(fv.value)]
            if gone:
                out.append(Flag(code="not_on_page", severity="warning", field=f"lines[{i}].{f}", agent="matcher", message=f"Line {i + 1}: \"{' '.join(gone)}\" was read but is not printed on the document; please compare"))
    return out

