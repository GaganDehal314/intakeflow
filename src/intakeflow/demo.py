"""Offline demo: a scripted stand-in for the model plus canned extractions for
the bundled sample documents. Lets prospects see the whole flow - ingestion,
triage, extraction, ERP matching, flags, review UI, CSV export - with no API key.
"""

from __future__ import annotations

import copy
import re
import shutil
from pathlib import Path

def fv(value, confidence=0.97, page=1, evidence=None):
    return {"value": value, "confidence": confidence, "page": page, "evidence": evidence or (str(value) if value is not None else None)}


def addr(name, line1, city, state, postal, line2=None):
    return {"name": name, "attention": None, "line1": line1, "line2": line2, "city": city, "state": state,
            "postal_code": postal, "country": None, "phone": None}


HEADER_NULLS = ["buyer_email", "buyer_phone", "requested_delivery_date", "currency", "order_notes", "order_total"]


def header(**kw):
    h = {k: fv(None, 0.0, None) for k in HEADER_NULLS}
    h.update(kw)
    return h


def line(cpn, vin, desc, qty, uom, price, conf=0.97):
    return {
        "line_number": fv(None, 0.0, None),
        "customer_part_number": fv(cpn or None),
        "vendor_item_number": fv(vin or None),
        "description": fv(desc),
        "quantity": fv(qty, conf),
        "uom": fv(uom),
        "unit_price": fv(price),
        "extended_price": fv(round(qty * price, 2)),
        "requested_date": fv(None, 0.0, None),
    }


MIDWEST_EXTRACT = {
    "header": header(
        po_number=fv("4500-7781"), po_date=fv("2026-11-10"), customer_name=fv("Midwest Industrial Supply, Inc."),
        buyer_name=fv("Dana Ruiz"),
        bill_to=fv(addr("Midwest Industrial Supply", "4200 West Lake Street", "Chicago", "IL", "60624")),
        ship_to=fv(addr("Midwest Industrial - Joliet", "2101 Mound Road", "Joliet", "IL", "60436", "Dock 4")),
        requested_ship_date=fv("2099-12-01"), ship_via=fv("UPS Ground"), freight_terms=fv("third_party"),
        carrier_account_number=fv("8X4V22"), payment_terms=fv("Net 30"),
        shipping_instructions=fv("Deliver Mon-Fri 7am-3pm.\nLiftgate required."), subtotal=fv(389.70),
    ),
    "line_items": [
        line("MIS-77812", "HX-1420-ZP", "1/4-20 x 2 hex bolt ZP", 500, "EACH", 0.38),
        line("MIS-77813", None, "1/4-20 hex nut SS", 2, "Box", 16.50),
        line(None, "77-200L", "Nitrile gloves L 100ct", 10, "BX", 12.95),
        line(None, "ZZ-999", "Safety glasses clear", 12, "EA", 3.10),
    ],
    "ambiguities": [],
    "document_notes": "",
}

GREATLAKES_EXTRACT = {
    "header": header(
        po_number=fv("GL-20931"), po_date=fv("2026-11-09"), customer_name=fv("GREAT LAKES FAB"),
        buyer_name=fv("M. Kowalski", 0.7),
        bill_to=fv(addr("Great Lakes Fabrication", "1550 Commerce Parkway", "Toledo", "OH", "43612")),
        ship_to=fv(addr("GLF Plant 2", "3300 Airport Highway", "Toledo", "OH", "43614")),
        requested_ship_date=fv(None, 0.0, None), ship_via=fv("Best Way"), freight_terms=fv("prepaid_and_add"),
        carrier_account_number=fv(None, 0.0, None), payment_terms=fv("Net 45"),
        shipping_instructions=fv(None, 0.0, None), subtotal=fv(102.00),
    ),
    "line_items": [line("GLF-B-14-2", None, "Bolt 1/4-20x2 zinc", 3, "BOX", 34.00)],
    "ambiguities": [{"field": "header.requested_ship_date", "issue": "Required date says 'ASAP'"}],
    "document_notes": "faxed",
}


class Handler:
    """Scripted model: returns canned answers per task, records what it saw."""

    def __init__(self):
        self.extracts: list[dict] = []
        self.seen: list[tuple[str, list[dict]]] = []

    def __call__(self, task, system, content, schema):
        self.seen.append((task, content))
        if task == "classify":
            n = sum(1 for b in content if b["type"] == "text" and b["text"].lstrip().startswith("--- Attachment"))
            return {"attachments": [{"index": i, "is_target": True, "document_type": "purchase_order",
                                     "confidence": 0.95, "reason": "PO"} for i in range(n)], "email_summary": ""}
        if task == "triage":
            n = sum(1 for b in content if b["type"] == "image")
            pages = [{"page": i + 1, "role": "order_content", "rotation_cw": 180, "handwritten": False, "legible": True,
                      "document_type": "purchase_order", "starts_document": False}
                     for i in range(n)]
            if n > 1:
                pages[0].update(role="cover_sheet", rotation_cw=0)
            return {"pages": pages}
        if task == "extract":
            return self.extracts.pop(0)
        if task == "match":
            ids = re.findall(r"CASE (c\d+)", content[0]["text"])
            return {"decisions": [{"case_id": c, "choice": 0, "confidence": 0.9, "reason": "closest record"} for c in ids]}
        raise AssertionError(task)


SAMPLE_EXTRACTS = {
    "po_midwest_clean.pdf": (MIDWEST_EXTRACT, "Dana Ruiz <dana@midwestindustrial.com>", "PO 4500-7781"),
    "po_greatlakes_fax.pdf": (GREATLAKES_EXTRACT, "Fax Server <fax@glfab.com>", "Fax from 4195550101"),
}


def run_demo(directory: Path) -> "Pipeline":
    from .config import load_config
    from .llm import FakeLLM
    from .orchestrator import Pipeline
    from . import samples

    template = Path(__file__).parent / "templates" / "purchase_order"
    if not (directory / "config.yaml").exists():
        shutil.copytree(template, directory, dirs_exist_ok=True)
    samples.main(directory / "samples")
    handler = Handler()
    p = Pipeline(load_config(directory / "config.yaml"), llm=FakeLLM(handler))
    for name, (extract, sender, subject) in SAMPLE_EXTRACTS.items():
        path = directory / "samples" / name
        if p.jobs.seen(__import__("hashlib").sha256(path.read_bytes()).hexdigest()):
            continue
        handler.extracts.append(copy.deepcopy(extract))
        p.process_file(path, sender=sender, subject=subject)
    return p
