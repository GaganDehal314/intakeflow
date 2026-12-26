"""The parts page (/parts) beside IntakeFlow's own review screen: lines, questions, instructions, families, records check.

It uses IntakeFlow's sign-in and roles: viewers look, reviewers decide and write instructions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from intakeflow.api import create_app
from intakeflow.auth import Principal
from intakeflow.models import Job, is_empty
from pydantic import BaseModel, Field

from .agent import ITEM, said
from .catalog import Item
from .families import Family
from .feedback import Instruction
from .pipeline import PartsPipeline
from .units import plain

UI = Path(__file__).parent / "ui"


class ChooseIn(BaseModel):
    item_number: str = Field(max_length=100)
    remember: bool = False
    version: str | None = None


class InstructionIn(BaseModel):
    job_id: str
    line: int
    text: str = Field(max_length=1000)
    item: str = Field(default="", max_length=100)
    one_customer: bool = False
    effects: list[dict[str, Any]] | None = Field(default=None, max_length=10)


class SwitchIn(BaseModel):
    on: bool


def build_app(p: PartsPipeline, **kw: Any) -> FastAPI:
    app = create_app(p, **kw)
    r = APIRouter()
    auth = app.state.auth

    def needs(role: str) -> Any:
        def dep(request: Request) -> Principal:
            return auth.require(request, role)
        return Depends(dep)

    Viewer, Reviewer = needs("viewer"), needs("reviewer")

    def job(job_id: str) -> Job:
        j = p.jobs.get(job_id)
        if j is None or j.document is None:
            raise HTTPException(404, "There is no such document")
        return j

    def item_view(it: Item) -> dict[str, Any]:
        price = it.row.get("list_price")
        return {"item_number": it.number, "description": it.description, "brand": it.row.get("brand") or "", "maker_number": it.row.get("manufacturer_part_number") or "", "available": plain(p.parts.shelves.total(it.number)),
                "price": price, "price_per": it.row.get("price_per") or 1, "status": it.row.get("status") or ""}

    def head(j: Job) -> dict[str, Any]:
        assert j.document is not None
        counts: dict[str, int] = {}
        for x in j.document.line_resolved:
            k = str(x.get("match") or "none")
            counts[k] = counts.get(k, 0) + 1
        h = {k: v.value for k, v in j.document.header.items()}
        return {"id": j.id, "type": j.document_type, "status": j.status, "party": j.document.resolved.get("party_name") or h.get("customer_name") or h.get("supplier_name") or j.sender,
                "number": next((h[k] for k in ("request_number", "po_number", "quote_number") if h.get(k)), None), "subject": j.subject, "at": j.created_at, "lines": len(j.document.lines), "counts": counts,
                "problems": sum(f.severity != "info" for f in j.flags)}

    # ------------------------------------------------------------------ documents

    @r.get("/api/parts/documents")
    def documents(who: Principal = Viewer) -> dict[str, Any]:
        jobs = p.jobs.list("needs_review", 100) + p.jobs.list("exported", 30)
        return {"items": [head(j) for j in jobs if j.document]}

    @r.get("/api/parts/documents/{job_id}")
    def document(job_id: str, who: Principal = Viewer) -> dict[str, Any]:
        j = job(job_id)
        assert j.document is not None
        cat = p.parts.matcher.catalog
        lines = []
        for i, ln in enumerate(j.document.to_plain()["lines"]):
            d = j.document.match_details.get(f"lines[{i}].{ITEM}", {})
            res = ln.pop("resolved")
            options = [{**item_view(cat.items[n]), "differs": c.get("differs", "")} for c in d.get("candidates", []) if (n := str(c["record"].get("item_number"))) in cat.items]
            lines.append({"n": i, "text": said(ln) or str(ln.get("their_part_number") or ""), "said": {k: v for k, v in ln.items() if not is_empty(v)}, "match": res.get("match") or "none", "reason": d.get("reason", ""), "how": d.get("how", ""),
                          "item": item_view(cat.items[res["item_number"]]) if res.get("item_number") in cat.items else None, "understood": d.get("understood"), "options": options, "result": res, "instructions": d.get("instructions", []),
                          "flags": [{"severity": f.severity, "message": f.message, "code": f.code} for f in j.flags if (f.field or "").startswith(f"lines[{i}].") and f.severity != "info"]})
        return {**head(j), "version": j.updated_at.isoformat(), "open_lines": lines, "header": {k: v.value for k, v in j.document.header.items() if not is_empty(v.value)}, "questions": j.document.resolved.get("questions", []),
                "total": j.document.resolved.get("total"), "flags": [{"severity": f.severity, "message": f.message} for f in j.flags if not (f.field or "").startswith("lines[") and f.severity != "info"], "notes": j.document.notes}

    @r.post("/api/parts/documents/{job_id}/lines/{line}/choose")
    def choose(job_id: str, line: int, body: ChooseIn, who: Principal = Reviewer) -> dict[str, Any]:
        job(job_id)
        p.choose_match(job_id, f"lines[{line}].{ITEM}", {"item_number": body.item_number}, body.remember, actor=who.name, version=body.version)
        return document(job_id, who)

    @r.get("/api/parts/documents/{job_id}/lines/{line}/suggest")
    def suggest(job_id: str, line: int, item: str, who: Principal = Viewer) -> dict[str, Any]:
        job(job_id)
        return {"suggestion": p.suggestion(job_id, line, item)}

    @r.get("/api/parts/items")
    def items(q: str = "", who: Principal = Viewer) -> dict[str, Any]:
        from .decide import Request as Ask

        q = q.strip()[:200]
        if len(q) < 2:
            return {"items": []}
        m = p.parts.matcher
        found = [h.item for h in m.catalog.by_number(q)] + m.decide(Ask(q)).options + m.catalog.by_words(q, 10)
        return {"items": [item_view(it) for it in {it.number: it for it in found}.values()][:15]}

    # ------------------------------------------------------------------ instructions

    def view(i: Instruction) -> dict[str, Any]:
        fam = p.parts.matcher.book.families.get(i.family)
        cust = next((x.get("name") for x in p.refs.table("customers") if str(x.get("customer_id")) == i.customer), i.customer)
        return {**{k: v for k, v in i.as_dict().items() if k != "example"}, "family_title": fam.title if fam else i.family, "customer_name": cust, "line": i.example.get("text") or i.example.get("their_number") or "",
                "item": i.example.get("item"), "effects_text": [effect(e, fam) for e in i.effects]}

    @r.get("/api/parts/instructions")
    def instructions(who: Principal = Viewer) -> dict[str, Any]:
        return {"items": [view(i) for i in reversed(p.memory.all()) if i.status != "draft"], "confirmed": len(p.memory.confirmed())}

    @r.post("/api/parts/instructions")
    def write(body: InstructionIn, who: Principal = Reviewer) -> dict[str, Any]:
        job(body.job_id)
        return view(p.propose(body.job_id, body.line, body.text, body.item, body.one_customer, who.name, body.effects))

    @r.post("/api/parts/instructions/{iid}/switch")
    def switch(iid: str, body: SwitchIn, who: Principal = Reviewer) -> dict[str, Any]:
        if p.memory.get(iid) is None:
            raise HTTPException(404, "There is no such instruction")
        i, changed = p.switch(iid, body.on, who.name)
        return {**view(i), "documents_changed": changed}

    # ------------------------------------------------------------------ families and records

    @r.get("/api/parts/families")
    def families(who: Principal = Viewer) -> dict[str, Any]:
        m = p.parts.matcher
        return {"items": [{"name": f.name, "title": f.title, "instructions": f.instructions, "looks_like": f.looks_like, "facts": [{"label": s["label"], "ask": s.get("ask", "")} for s in f.facts.values()],
                           "count": len(m.catalog.by_family.get(f.name, ())), "notes": [n["text"] for n in m.book.notes if n["family"] == f.name]} for f in m.book.families.values()]}

    @r.get("/api/parts/health")
    def health(who: Principal = Viewer) -> dict[str, Any]:
        cat = p.parts.matcher.catalog
        h = cat.health()
        short = lambda ns: [{"item_number": n, "description": cat.items[n].description, "unread": " ".join(cat.items[n].part.unread)} for n in ns[:200]]  # noqa: E731
        return {"items": h["items"], "families": h["families"], "doubles": [short(d) for d in h["doubles"][:200]], "doubles_count": len(h["doubles"]), "no_family": short(h["no_family"]), "no_family_count": len(h["no_family"]),
                "partly_read": short(h["partly_read"]), "partly_count": len(h["partly_read"]), "unread_words": h["unread_words"]}

    @r.get("/parts/{name}.{ext}")
    def asset(name: str, ext: str) -> FileResponse:
        if f"{name}.{ext}" not in {"parts.js", "parts.css"}:
            raise HTTPException(404, "not found")
        return FileResponse(UI / f"{name}.{ext}", headers={"Cache-Control": "no-cache"})

    @r.get("/parts")
    def page() -> FileResponse:
        return FileResponse(UI / "parts.html", media_type="text/html", headers={"Cache-Control": "no-cache"})

    app.router.routes[:0] = r.routes  # before IntakeFlow's catch-all addresses
    return app


def effect(e: dict[str, Any], fam: Family | None) -> str:
    """An effect in words: what the code will do, whatever the sentence said."""
    name = lambda k: fam.label(k) if fam else k  # noqa: E731
    pairs = lambda d: ", ".join(f"{name(k)} {v}" for k, v in (d or {}).items())  # noqa: E731
    when = f" for {pairs(e['when'])}" if e.get("when") else ""
    if e["do"] == "means":
        return f"\"{e['phrase']}\" is read as {pairs(e['facts'])}"
    if e["do"] == "ignore":
        return f"\"{e['phrase']}\" is skipped"
    if e["do"] == "assume":
        return f"without a {name(e['fact'])}, {e['value']} is taken{when}"
    return f"a person always looks{when}" + (f", unless the {name(e['fact'])} is written" if e.get("fact") else "")
