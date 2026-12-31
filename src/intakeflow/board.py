"""The layouts board: documents grouped by the form they are printed on, read by rules, corrected by people.

Three parts meet here. clusters.py puts pages of one form together, never asking who sent them. zones.py reads a page
with rules. This module feeds both from the documents of a pipeline, picks the page each group's first rules are
drawn from, and keeps what people taught.

The board reads beside the normal reading and releases nothing. It is the place to see how far rules alone get on a set
of documents, and to teach them. `intakeflow layouts --pack NAME` writes the same board as one web page to show around.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import clusters, zones
from .agents.validation import label
from .config import DocumentType
from .models import Job
from .orchestrator import Conflict, Pipeline
from .pdf import clean_pdf
from .words import DocumentWords, Line, Word, document_words, ocr_available

log = logging.getLogger(__name__)

UI = Path(__file__).parent / "ui"
MOST = 400  # documents on one board
COMMON = {"AS", "PRINTED", "NUMBER", "THE", "FOR", "AND", "WITH", "OF", "TO", "IN", "THIS", "THAT", "AT", "ON", "BY", "OR", "AN", "IS", "WHO"}


# ----------------------------------------------------------------- what people taught, and where it is kept


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Taught(_Strict):
    """One rule a person approved. says: a phrase settles the field. blank: what an empty place means. means: what an abbreviation stands for."""

    id: str = Field(max_length=80)
    kind: Literal["says", "blank", "means"]
    field: str = Field(max_length=80)
    text: str = Field(default="", max_length=200)
    value: Any = None
    by: str = Field(default="", max_length=200)
    at: str = Field(default="", max_length=40)


class LayoutState(_Strict):
    id: str = Field(pattern=r"^L\d{1,4}$")
    name: str = Field(max_length=80)
    first: str = Field(max_length=80)
    labels: list[tuple[str, float, float]] = Field(max_length=2000)
    rules: dict[str, Any]


class Entry(_Strict):
    at: str = Field(default="", max_length=40)
    by: str = Field(default="", max_length=200)
    what: str = Field(max_length=500)
    before: int = 0
    after: int = 0


class Paper(_Strict):
    """Something wrong with the paper itself. It stays as printed and never becomes a rule."""

    field: str = Field(default="", max_length=120)
    text: str = Field(max_length=500)
    action: Literal["ask", "accept", "corrected"]
    done: bool = False


class State(_Strict):
    version: int = 0
    layouts: list[LayoutState] = Field(default_factory=list, max_length=500)
    placed: dict[str, str] = Field(default_factory=dict)  # document -> layout, once a person decided it
    shared: list[Taught] = Field(default_factory=list, max_length=500)
    fixes: dict[str, dict[str, Any]] = Field(default_factory=dict)  # document -> field path -> value, true for that one only
    paper: dict[str, list[Paper]] = Field(default_factory=dict)
    history: list[Entry] = Field(default_factory=list, max_length=2000)

    def check(self, dt: DocumentType) -> None:
        """Rules are data that code follows: refuse any it could not follow."""
        known = {f.name for f in (*dt.header_fields, *dt.line_item_fields)}
        for t in self.shared:
            if t.field not in known:
                raise ValueError(f"There is no field {t.field!r}")
        for lay in self.layouts:
            taught = [Taught.model_validate(t) for t in lay.rules.get("taught", [])]
            rules = [*lay.rules.get("header", {}).items(), *((lay.rules.get("table") or {}).get("fields") or {}).items()]
            for name in [*(t.field for t in taught), *(n for n, _ in rules)]:
                if name not in known:
                    raise ValueError(f"There is no field {name!r}")
            try:
                zones.read(specs(dt), lay.rules, [t.model_dump() for t in self.shared], [[["X", 0.0, 0.0, 1.0, 1.0]]])
            except (KeyError, TypeError, IndexError, AttributeError) as e:
                raise ValueError(f"{lay.name}: this rule is incomplete ({type(e).__name__}: {e})") from e


_saving = threading.Lock()


def _key(dt: DocumentType) -> str:
    return f"layouts:{dt.name}"


def load(p: Pipeline, dt: DocumentType) -> State:
    raw = p.jobs.get_meta(_key(dt))
    return State.model_validate_json(raw) if raw else State()


def save(p: Pipeline, dt: DocumentType, state: State) -> State:
    """Store the board. Refused when somebody else saved in the meantime."""
    state.check(dt)
    with _saving:
        if load(p, dt).version != state.version:
            raise Conflict("Somebody changed the layouts in the meantime. Load the page again.")
        state = state.model_copy(update={"version": state.version + 1})
        p.jobs.set_meta(_key(dt), state.model_dump_json())
    return state


# ----------------------------------------------------------------- documents


def specs(dt: DocumentType) -> dict[str, dict[str, dict[str, Any]]]:
    """The fields of a document type, as the reader needs them. `words`: what a printed label of the field may say."""
    def one(f: Any) -> dict[str, Any]:
        words: dict[str, int] = {}
        for weight, text in ((1, f.description), (2, " ".join(f.aliases)), (2, f.name.replace("_", " "))):
            words.update({w: weight for w in re.findall(r"[A-Z]{3,}", text.upper()) if w not in COMMON})
        return {"type": f.type, "required": f.required, "options": list(f.enum_values or []), "words": words, "label": label(f.name)}

    return {"header": {f.name: one(f) for f in dt.header_fields}, "line": {f.name: one(f) for f in dt.line_item_fields}}


def _words(p: Pipeline, job: Job) -> DocumentWords | None:
    """The printed words of a document, kept next to its file because reading a scan takes seconds."""
    data = p.jobs.load_file(job.sha256)
    if data is None:
        return None
    name = words_name(job)
    kept = p.jobs.load_file(job.sha256, name)
    raw = json.loads(kept) if kept else None
    if raw is None or (raw["source"] == "none" and ocr_available()):
        doc = document_words(clean_pdf(data, job.pages) if job.pages else data, ocr=True, max_pages=3)
        raw = {"source": doc.source, "pages": doc.pages, "lines": [
            [[[w.text, *(round(v, 1) for v in (w.x0, w.y0, w.x1, w.y1)), w.page] for w in ln.words], ln.segments] for ln in doc.lines]}
        if kept:
            (p.jobs.files / f"{job.sha256}.{name}").unlink(missing_ok=True)
        p.jobs.save_file(job.sha256, json.dumps(raw, ensure_ascii=False).encode(), name)
    return DocumentWords([Line([Word(*w) for w in ws], [(a, b) for a, b in seg]) for ws, seg in raw["lines"]], raw["source"], raw["pages"])


def words_name(job: Job) -> str:
    """One file can hold several documents, so the pages are part of the name."""
    pages = ",".join(f"{x.index}r{x.rotation}{x.role}" for x in job.pages)
    return f"words-{hashlib.sha256(pages.encode()).hexdigest()[:12]}.json"


def _known(job: Job) -> dict[str, Any]:
    d = job.document
    if d is None:
        return {"header": {}, "lines": []}
    return {"header": {k: v.value for k, v in d.header.items()}, "lines": [{k: v.value for k, v in ln.items()} for ln in d.lines]}


def _filled(known: dict[str, Any]) -> set[str]:
    return {zones.norm(w) for ln in known["lines"] for v in ln.values() if isinstance(v, str) for w in v.split()}


def _in_frame(rows: zones.Rows, masked: set[str]) -> list[clusters.Label]:
    return [(zones.norm(w[0]), w[1], zones.mid(w)) for r in rows for w in r
            if len(zones.norm(w[0])) >= 3 and not re.search(r"\d", w[0]) and zones.norm(w[0]) not in masked]


class _Doc:
    def __init__(self, job: Job, words: DocumentWords):
        self.job, self.words, self.known = job, words, _known(job)
        self.masked = clusters.party_words(self.known["header"])
        self.page = clusters.Page(job.id, words, self.masked)
        self.features = clusters.features(words, self.masked)
        self.match = clusters.Match("new", None, 0.0, 0.0)
        self.rows: zones.Rows = []


def _right(sp: dict[str, Any], rules: dict[str, Any], d: _Doc, rows: zones.Rows) -> int:
    """How many fields the rules read right on a page, everywhere they appear on it."""
    ok: dict[str, bool] = {}
    for path, good in zones.compare(sp, zones.plain(zones.read(sp, rules, [], rows)), d.known).items():
        name = path.split(".")[0] + path.split(".")[-1]
        ok[name] = ok.get(name, True) and good
    return sum(ok.values())


def _start(sp: dict[str, Any], members: list[_Doc], shared: list[dict[str, Any]]) -> tuple[_Doc, list[clusters.Label], dict[str, Any]]:
    """The first rules of a group: from the one member that says most about the form. Its values must be known, no other's are used."""
    best: tuple[int, _Doc, list[clusters.Label], dict[str, Any]] | None = None
    done = [d for d in members if d.job.status in ("exported", "approved")] or [d for d in members if d.job.document] or members
    for d in done[:clusters.MEMBERS]:
        flat = clusters.level(d.words)
        rows = clusters.straighten(d.words, flat)
        base = _in_frame(rows, d.masked)
        others = [clusters.straighten(o.words, clusters.align(base, o.features)[1]) for o in members if o is not d][:clusters.MEMBERS]
        fixed = clusters.fixed_words([rows, *others], _filled(d.known))
        rules = zones.learn(sp, rows, d.known, [list(x) for x in fixed], shared, others)
        n = _right(sp, rules, d, rows)
        if best is None or n > best[0]:
            best = (n, d, fixed, rules)
    assert best
    return best[1], best[2], best[3]


def collect(p: Pipeline, dt: DocumentType) -> dict[str, Any]:
    """Everything the board shows: documents in their groups, each group's rules, and what people taught."""
    state = load(p, dt)
    sp = specs(dt)
    shared = [t.model_dump() for t in state.shared]
    jobs = [j for j in p.jobs.list(limit=MOST, document_type=dt.name) if j.document is not None and j.status not in ("ignored", "rejected", "failed")]
    docs: list[_Doc] = []
    for j in sorted(jobs, key=lambda j: (j.created_at, j.id)):
        words = _words(p, j)
        if words is not None:
            docs.append(_Doc(j, words))
    by_id = {d.job.id: d for d in docs}

    # Known layouts first, then a new group for every form nobody has seen before.
    forms = [clusters.Form(lay.id, lay.first, [(zones.norm(t), x, y) for t, x, y in lay.labels if len(zones.norm(t)) >= 3]) for lay in state.layouts]
    old = {f.id for f in forms}
    new: list[clusters.Form] = []
    number = max([int(f.id[1:]) for f in forms], default=0)
    for d in docs:
        if state.placed.get(d.job.id) in old:
            continue
        d.match = clusters.match(forms, d.page) if forms else clusters.Match("new", None, 0.0, 0.0)
        if d.match.state in ("new", "unreadable") and d.features:
            d.match = clusters.put(new, d.page)
    # With all pages in, a group's fixed words are settled: give every page of the new groups its final place.
    for d in docs:
        if d.match.form in old or d.job.id in state.placed or not d.features:
            continue
        d.match = clusters.match([*forms, *new], d.page)

    layouts = {lay.id: lay for lay in state.layouts}
    renamed: dict[str, str] = {}
    for f in new:
        members = [d for d in docs if d.match.form == f.id and d.match.state == "known" and f.id not in old]
        if not members:
            continue
        number += 1
        first, labels, rules = _start(sp, members, shared)
        renamed[f.id] = f"L{number}"
        layouts[f"L{number}"] = LayoutState(id=f"L{number}", name=f"Layout {number}", first=first.job.id, labels=labels, rules=rules)

    for d in docs:
        m = d.match
        m.form = state.placed.get(d.job.id) if d.job.id in state.placed else m.form if m.form in old else renamed.get(m.form or "")
        lay = layouts.get(m.form or "")
        if lay is None:
            d.match = clusters.Match("unreadable" if len(d.features) < 6 else "unclear", None, m.score, m.second, clusters.SAME)
            d.rows = clusters.straighten(d.words, clusters.SAME) if d.words.lines else []
            continue
        words = _in_frame([[[w.text, w.x0, w.y0, w.x1, w.y1] for ln in d.words.lines for w in ln.words if ln.page == d.words.lines[0].page]], d.masked)
        flat = clusters.level(d.words) if d.job.id == lay.first else None
        frame = [(t, x, y) for t, x, y in lay.labels if len(t) >= 3]
        share, fit = clusters.align(frame, words)
        if flat is not None:
            fit = flat
        d.match = clusters.Match("known" if d.job.id in state.placed else m.state, lay.id, m.score or share, m.second, fit)
        d.rows = clusters.straighten(d.words, fit)

    grown = State(**{**state.model_dump(), "layouts": [x.model_dump() for x in layouts.values()]})
    if len(grown.layouts) != len(state.layouts):  # the rules a group starts with stay the same from here on
        try:
            grown = save(p, dt, grown)
        except Conflict:
            grown = load(p, dt)
    return {
        "title": label(dt.name), "type": dt.name, "specs": sp, "state": grown.model_dump(),
        "types": [{"name": t.name, "label": label(t.name)} for t in p.cfg.document_types],
        "sums": [[r.field.split(".")[-1], r.result.split(".")[-1]] for r in p.cfg.rules
                 if r.type == "sum" and (r.field or "").startswith("line.") and (r.result or "").startswith("header.")],
        "docs": [_shown(by_id[j.id], dt) for j in sorted(jobs, key=lambda j: (j.created_at, j.id)) if j.id in by_id],
    }


def _shown(d: _Doc, dt: DocumentType) -> dict[str, Any]:
    j, m = d.job, d.match
    number = next((str(v) for k, v in d.known["header"].items() if k.endswith("_number") and v), "") or j.attachment_name
    keep = {f.name for f in dt.header_fields}
    return {
        "id": j.id, "name": number, "file": j.attachment_name, "at": j.created_at.isoformat(), "layout": m.form, "match": m.state,
        "score": round(m.score, 2), "second": round(m.second, 2), "source": d.words.source, "pages": d.words.pages, "fit": [round(x, 6) for x in m.fit],
        "rows": d.rows, "known": {"header": {k: v for k, v in d.known["header"].items() if k in keep}, "lines": d.known["lines"]},
        "approved": j.status in ("exported", "approved"),
        "flags": [{"code": f.code, "text": f.message, "field": f.field or ""} for f in j.flags if f.severity == "error"],
    }


def page_image(p: Pipeline, job: Job, dpi: int = 120, side: int = 1500) -> bytes | None:
    """The first page of a document, upright."""
    from .pdf import render_page_png

    data = p.jobs.load_file(job.sha256)
    if data is None:
        return None
    return render_page_png(clean_pdf(data, job.pages) if job.pages else data, 0, dpi=dpi, max_side=side)


# ----------------------------------------------------------------- one page to show around


def record_words(p: Pipeline) -> dict[str, Any]:
    """The words of every document, to put beside a pack's recordings: the scans then need no OCR engine to be shown."""
    out: dict[str, Any] = {}
    for j in p.jobs.list(limit=MOST):
        kept = p.jobs.load_file(j.sha256, words_name(j)) if j.document else None
        if kept:
            out.setdefault(j.sha256, {})[words_name(j)] = json.loads(kept)
    return dict(sorted(out.items()))


def _themed(css: str) -> str:
    """The dark colours also follow a theme that the page around this one sets."""
    m = re.search(r"@media \(prefers-color-scheme:dark\)\{:root\{(.*?)\}\}", css, re.S)
    assert m
    dark = m[1]
    return css.replace(m[0], f"@media (prefers-color-scheme:dark){{:root:not([data-theme=light]){{{dark}}}}}\n:root[data-theme=dark]{{{dark};color-scheme:dark}}\n:root[data-theme=light]{{color-scheme:light}}")


def build_board(pack: str) -> str:
    """The board on the sample documents of a pack, as one web page that works without a server."""
    import base64
    import io
    import tempfile

    from PIL import Image

    from .demo import run_demo

    with tempfile.TemporaryDirectory() as tmp:
        p = run_demo(Path(tmp), pack)
        data = collect(p, p.cfg.document_types[0])
        for d in data["docs"]:
            job = p.jobs.get(d["id"])
            png = page_image(p, job, dpi=100, side=1100) if job else None
            if png:
                img = Image.open(io.BytesIO(png)).convert("RGB")
                r, g, b = img.split()
                out = io.BytesIO()
                (r if r.tobytes() == g.tobytes() == b.tobytes() else img).save(out, format="JPEG", quality=58, optimize=True)
                d["image"] = "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
    page = (UI / "layouts.html").read_text(encoding="utf-8")
    text = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")
    for old, new in {
        '<link rel="icon" href="/ui/icon.svg" type="image/svg+xml">\n': "",
        '<link rel="stylesheet" href="/ui/style.css">\n<link rel="stylesheet" href="/ui/layouts.css">': "<style>\n" + _themed((UI / "style.css").read_text(encoding="utf-8")) + (UI / "layouts.css").read_text(encoding="utf-8") + "</style>",
        '<script src="/ui/side.js" defer></script>\n<script src="/ui/zones.js" defer></script>\n<script src="/ui/layouts.js" defer></script>\n': "",
        "</body>": f'<script type="application/json" id="data">{text}</script>\n<script>\n{(UI / "zones.js").read_text(encoding="utf-8")}\n</script>\n'
                   f'<script>\n{(UI / "layouts.js").read_text(encoding="utf-8")}\n</script>\n</body>',
    }.items():
        assert page.count(old) == 1, old
        page = page.replace(old, new)
    return page
