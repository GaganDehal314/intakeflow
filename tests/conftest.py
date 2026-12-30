from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

from canned import GREATLAKES_EXTRACT, MIDWEST_EXTRACT, Handler, line  # noqa: E402,F401

from intakeflow import samples as make_samples  # noqa: E402
from intakeflow.config import load_config  # noqa: E402
from intakeflow.llm import FakeLLM  # noqa: E402
from intakeflow.orchestrator import Pipeline  # noqa: E402

TEMPLATE = ROOT / "src" / "intakeflow" / "templates" / "purchase_order"


@pytest.fixture
def tenant(tmp_path: Path) -> Path:
    d = tmp_path / "tenant"
    shutil.copytree(TEMPLATE, d)
    return d


@pytest.fixture
def handler() -> Handler:
    return Handler()


@pytest.fixture
def pipeline(tenant: Path, handler: Handler) -> Pipeline:
    cfg = load_config(tenant / "config.yaml")
    return Pipeline(cfg, llm=FakeLLM(handler))


@pytest.fixture
def samples(tmp_path: Path) -> Path:
    out = tmp_path / "samples"
    make_samples.main(out)
    return out


def write_config(path: Path, mutate) -> None:
    raw = yaml.safe_load(path.read_text())
    mutate(raw)
    path.write_text(yaml.safe_dump(raw))


# ---------------------------------------------------------------- scripted model for any document type


class Script:
    """Answers every agent from plain values, so a test reads like the document it describes.

    documents: extraction answers in reading order ({"header": {...}, "lines": [...]}), looked up by
    document type; pages: triage answers for multi-page files.
    """

    def __init__(self):
        self.documents: dict[str, list[dict]] = {}
        self.pages: list[dict] = []
        self.type = "purchase_order"
        self.verify: dict | None = None
        self.calls: list[str] = []
        self.seen: list[tuple[str, str, str]] = []  # task, instructions, text of the request
        self.answers: list[dict] = []  # to a reviewer's points
        self.fail: Exception | None = None

    def add(self, document_type: str, header: dict, lines: list[dict] | None = None, **meta) -> Script:
        self.type = document_type
        self.documents.setdefault(document_type, []).append({"header": header, "lines": lines or [], **meta})
        return self

    @staticmethod
    def _fields(schema: dict, values: dict, conf: dict) -> dict:
        return {k: {"value": values.get(k), "confidence": conf.get(k, 0.97) if values.get(k) is not None else 0,
                    "page": 1 if values.get(k) is not None else None, "evidence": None} for k in schema["properties"]}

    def __call__(self, task, system, content, schema):
        self.calls.append(task)
        self.seen.append((task, system, "\n".join(b.get("text", "") for b in content)))
        if self.fail:
            raise self.fail
        if task == "classify":
            n = sum(1 for b in content if b["type"] == "text" and b["text"].lstrip().startswith("--- Attachment"))
            return {"attachments": [{"index": i, "is_target": self.type != "none", "document_type": self.type,
                                     "confidence": 0.95, "reason": "test"} for i in range(n)], "email_summary": ""}
        if task == "triage":
            base = {"role": "order_content", "rotation_cw": 0, "handwritten": False, "legible": True, "starts_document": False}
            n = sum(1 for b in content if b["type"] == "image")
            return {"pages": [{**base, "document_type": self.type, **(self.pages[i] if i < len(self.pages) else {}), "page": i + 1}
                              for i in range(n)]}
        if task == "extract":
            name = next(t for t in self.documents if f" {t} " in f" {content[-1]['text']} ")
            d = self.documents[name].pop(0)
            out = {"header": self._fields(schema["properties"]["header"], d["header"], d.get("confidence", {})),
                   "ambiguities": d.get("ambiguities", []), "document_notes": ""}
            if "line_items" in schema["properties"]:
                item = schema["properties"]["line_items"]["items"]
                out["line_items"] = [self._fields(item, ln, {}) for ln in d["lines"]]
            if "feedback_answers" in schema["properties"]:
                out["feedback_answers"] = self.answers
            return out
        if task == "verify":
            return self.verify
        if task == "match":
            import re

            return {"decisions": [{"case_id": c, "choice": 0, "confidence": 0.9, "reason": "closest record"}
                                  for c in re.findall(r"CASE (c\d+)", content[0]["text"])]}
        raise AssertionError(task)


def make_tenant(tmp_path: Path, template: str, mutate=None) -> Path:
    d = tmp_path / template
    if not d.exists():
        shutil.copytree(ROOT / "src" / "intakeflow" / "templates" / template, d)
    if mutate:
        write_config(d / "config.yaml", mutate)
    return d


def make_pipeline(tmp_path: Path, template: str, script: Script, mutate=None, **kw) -> Pipeline:
    cfg = load_config(make_tenant(tmp_path, template, mutate) / "config.yaml")
    cfg.workers = 1  # the script hands out its answers in reading order, so documents are read one after the other
    p = Pipeline(cfg, llm=FakeLLM(script), connectors=[], **kw)
    import datetime

    p.ctx.as_of = datetime.date(2026, 12, 22)
    return p


def text_pdf(*pages: str) -> bytes:
    """A PDF with a text layer: one string per page, one line of text per row."""
    import io

    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for p in pages:
        for i, row in enumerate(p.splitlines()):
            for j, cell in enumerate(row.split("|")):
                c.drawString(50 + j * 110, 740 - i * 20, cell.strip())
        c.showPage()
    c.save()
    return buf.getvalue()


SUMMIT_PO = {"po_number": "S-1", "po_date": "2026-12-14", "customer_name": "Summit Hardware & Tool Co.",
             "bill_to": {"line1": "88 Ridge Rd", "city": "Denver", "state": "CO", "postal_code": "80205"},
             "ship_to": {"name": "Summit Hardware", "line1": "88 Ridge Rd", "city": "Denver", "state": "CO", "postal_code": "80205"},
             "requested_ship_date": "2027-01-15", "freight_terms": "prepaid"}
BOLT = {"vendor_item_number": "HX-1420-ZP", "description": "Hex bolt 1/4-20 x 2", "quantity": 12, "uom": "BX", "unit_price": 38.0}


def summit_order(script: Script, number: str = "S-1", **line_changes) -> Script:
    return script.add("purchase_order", {**SUMMIT_PO, "po_number": number}, [{**BOLT, **line_changes}])


@pytest.fixture
def script() -> Script:
    return Script()


@pytest.fixture
def no_recogniser(monkeypatch):
    """Text recognition on scans is slow. test_scan_words.py tests it."""
    from intakeflow import scan_words

    monkeypatch.setattr(scan_words, "ocr_available", lambda: False)
