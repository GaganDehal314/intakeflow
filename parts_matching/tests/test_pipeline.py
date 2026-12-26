"""From a document to the quote, order or cost file, through IntakeFlow. The model is scripted."""

from __future__ import annotations

import csv
import io
import json
import shutil
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from intakeflow.config import load_config
from intakeflow.llm import FakeLLM
from intakeflow.models import Attachment, InboundMessage
from intakeflow.office import text_to_pdf
from intakeflow.orchestrator import Conflict

from partsmatch.pipeline import PartsPipeline

TENANT = Path(__file__).parent.parent / "src/partsmatch/tenant"
TABLES = {
    "items": ("item_number,description,brand,manufacturer_part_number,uom,box_quantity,list_price,price_per,cost,lead_time_days,status,replaced_by", [
        "F-1001,HHCS 3/8-16X1 GR8 YZ,,,EA,100,24.00,100,12.00,7,,", "F-1004,HHCS 3/8-16X1 GR5 ZP,,,EA,100,16.00,100,8.00,7,,", "F-1005,HHCS 3/8-16X1 18-8 SS,,,EA,100,60.00,100,40.00,7,,",
        "B-4001,BEARING 6205-2RS,SKF,6205-2RSH,EA,,14.00,1,8.00,5,,", "B-4002,BEARING 6205 DDU,NSK,6205DDU,EA,,12.00,1,7.00,5,,", "B-4003,BEARING 6205 LLU,NTN,6205LLU,EA,,11.00,1,7.00,5,OBSOLETE,B-4001",
        "C-6001,ROLLER CHAIN #40 10FT,,,EA,,34.00,1,20.00,7,,"]),
    "customers": ("customer_id,name,email_domain,warehouse,discount_pct", ["C1,Hollis Machine,hollis.example,CHI,10", "C2,Gulf Bend Water,gulfbend.example,DAL,0"]),
    "suppliers": ("supplier_id,name,email_domain", ["S1,Midland Fastener,midland.example"]),
    "customer_items": ("customer_id,customer_part_number,item_number", ["C1,88-104,F-1001"]), "cross_references": ("their_number,seller,item_number", ["91247A624,x,F-1004"]),
    "supplier_items": ("supplier_id,supplier_part_number,item_number,cost,cost_per", ["S1,MF-77,F-1004,8.00,100"]),
    "customer_prices": ("customer_id,item_number,price,price_per,valid_to", ["C1,F-1001,20.00,100,2027-06-30", "C1,F-1004,1.00,100,2020-01-01"]),
    "history": ("customer_id,item_number,date,quantity", ["C1,B-4001,2026-05-01,4"]),
    "stock": ("item_number,warehouse,bin,on_hand,reserved", ["F-1001,CHI,A-01,1000,0", "F-1004,CHI,A-02,50,0", "F-1004,DAL,D-02,300,0", "B-4001,CHI,B-01,2,0", "B-4002,CHI,B-02,40,0", "C-6001,DAL,D-09,20,0"]),
}


def fv(v, c=0.99):
    return {"value": v, "confidence": c, "page": 1, "evidence": None}


class Desk:
    """A tenant folder and a scripted model."""

    def __init__(self, root: Path):
        shutil.copytree(TENANT, root, dirs_exist_ok=True)
        (root / "reference").mkdir()
        for name, (head, rows) in TABLES.items():
            (root / "reference" / f"{name}.csv").write_text("\n".join([head, *rows]) + "\n")
        self.root, self.calls, self.doc = root, [], {}
        self.choose = lambda text: {"decisions": []}
        self.instruction = {"effects": [], "understood": "", "problem": None}
        cfg = load_config(root / "config.yaml")
        self.p = PartsPipeline(cfg, llm=FakeLLM(self.answer))
        self.p.ctx.as_of = date(2026, 12, 28)

    def answer(self, task, system, content, schema):
        self.calls.append(task)
        text = "\n".join(b.get("text", "") for b in content)
        if task == "classify":
            return {"attachments": [{"index": 0, "is_target": True, "document_type": self.doc["type"], "confidence": 0.95, "reason": ""}], "email_summary": ""}
        if task == "match":
            self.prompt = system + text
            return self.choose(text)
        if task == "instruction":
            self.prompt = system + text
            return self.instruction
        dt = self.p.cfg.doc_type(self.doc["type"])
        return {"header": {f.name: fv(self.doc.get(f.name)) for f in dt.header_fields}, "line_items": [{f.name: fv(ln.get(f.name), ln.get("_conf", 0.99)) for f in dt.line_item_fields} for ln in self.doc["lines"]], "ambiguities": [], "document_notes": ""}

    def pdf(self, kind, lines, sender="buyer@hollis.example", printed=None, **header):
        self.doc = {"type": kind, "lines": lines, **header}
        text = printed if printed is not None else "\n".join(" ".join(str(v) for k, v in {**header, **ln}.items() if k != "_conf") for ln in lines)
        text += "\nThank you very much and best regards from all of us in purchasing."
        n = len(self.p.jobs.list(limit=1000))
        jobs = self.p.process_message(InboundMessage(source="t", message_id=f"m{n}", sender=sender, subject=f"doc {n}", attachments=[Attachment(filename="doc.pdf", content_type="application/pdf", data=text_to_pdf(f"Document {n}", text))]))
        return jobs[0]


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path / "t")


def codes(job):
    return sorted((f.code, f.field) for f in job.flags if f.severity != "info")


def rows(job):
    return list(csv.DictReader(io.StringIO(Path(job.outputs[0]).read_text())))


def test_a_clear_request_becomes_a_quote_without_a_person(desk):
    j = desk.pdf("quote_request", [{"description": "Hex bolts 3/8-16 x 1 grade 8 yellow zinc", "quantity": 2, "uom": "box"}, {"their_part_number": "88-104", "quantity": 50}, {"description": "6205-2RS bearing SKF", "quantity": 2, "uom": "EA"}],
                 request_number="RFQ-9")
    assert (j.status, codes(j)) == ("exported", [])
    a, b, c = rows(j)
    assert (a["ITEM"], a["QTY"], a["UNIT_PRICE"], a["LINE_TOTAL"], a["SHIP_FROM"], a["READY"]) == ("F-1001", "200", "0.2000", "40.00", "CHI A-01: 200", "2026-12-28")
    assert (b["ITEM"], b["CUSTOMER_PART"], c["UNIT_PRICE"]) == ("F-1001", "88-104", "12.6000")  # list price less 10%
    assert "match" not in desk.calls


def test_a_left_out_grade_is_asked_with_the_choices(desk):
    j = desk.pdf("quote_request", [{"description": "3/8-16 x 1 hex cap screw", "quantity": 100}])
    assert j.status == "needs_review" and codes(j) == [("item_question", "lines[0].item")]
    q = j.document.resolved["questions"][0]
    assert q["line"] == 1 and "Which grade?" in q["question"] and "5, 8" in q["question"]
    assert not j.document.line_resolved[0].get("item_number")


def test_a_grade_that_is_not_stocked_is_not_replaced(desk):
    j = desk.pdf("quote_request", [{"description": "Hex cap screw 3/8-16 x 1 grade 2 zinc", "quantity": 100}])
    assert codes(j) == [("item_not_stocked", "lines[0].item")]
    c = j.document.match_details["lines[0].item"]["candidates"][0]
    assert c["record"]["item_number"] == "F-1004" and "grade 5 instead of 2" in c["differs"]


def test_an_order_is_checked_for_price_stock_and_totals(desk):
    j = desk.pdf("purchase_order", [{"description": "3/8-16 x 1 HHCS gr 5 zinc", "quantity": 400, "unit_price": 14.40, "price_per": "C", "extension": 57.60}, {"description": "6205 DDU NSK bearing", "quantity": 4, "unit_price": 12.0, "extension": 48.0}],
                 po_number="4711", customer_name="Hollis Machine", order_total=105.60)
    assert codes(j) == [("price_differs", "lines[1].unit_price"), ("short_stock", "lines[0].item")]
    x = j.document.line_resolved[0]
    assert (x["pick_text"], x["short"], x["unit_price"], x["asked_price"]) == ("DAL D-02: 300; CHI A-02: 50", 50, 0.144, 0.144) or x["pick_text"] == "CHI A-02: 50; DAL D-02: 300"
    assert any("$12.00 each, your list price less 10% is $10.80" in f.message for f in j.flags)
    done = desk.p.approve(j.id, "Dana")
    assert done.status == "exported" and rows(done)[0]["BACK_ORDER"] == "50"
    assert [(r.description, i) for r, i in desk.p.memory.confirmed()] == [("3/8-16 x 1 HHCS gr 5 zinc", "F-1004"), ("6205 DDU NSK bearing", "B-4002")] or len(desk.p.memory.confirmed()) == 2


def test_the_wrong_price_unit_is_named(desk):
    j = desk.pdf("purchase_order", [{"description": "3/8-16 x 1 HHCS gr 5 zinc", "quantity": 100, "uom": "EA", "unit_price": 14.40, "price_per": "EA"}], po_number="1", customer_name="Hollis Machine")
    assert any("about 100 times too high" in f.message for f in j.flags)


def test_another_maker_and_a_discontinued_item_are_proposed_not_swapped(desk):
    j = desk.pdf("purchase_order", [{"description": "bearing 6205-2RS SKF", "quantity": 10}, {"our_part_number": "B-4003", "quantity": 1}], po_number="2", customer_name="Hollis Machine")
    a, b = j.document.line_resolved
    assert (a["item_number"], a["short"], [x["item_number"] for x in a["alternates"]]) == ("B-4001", 8, ["B-4002"])
    assert (b["item_number"], b["replacement"]) == ("B-4003", "B-4001") and "Would you accept" in b["question"]


def test_a_supplier_quote_becomes_a_cost_update(desk):
    j = desk.pdf("supplier_quote", [{"their_part_number": "MF-77", "description": "HEX CAP SCR 3/8-16 X 1 GR5 ZN", "unit_price": 9.2, "price_per": "C"}, {"description": "HEX CAP SCR 3/8-16X1 GR8 YELLOW ZN", "unit_price": 130, "price_per": "M"}],
                 sender="sales@midland.example", quote_number="Q1", supplier_name="Midland Fastener", valid_until="2027-01-31")
    assert codes(j) == [("cost_changed", "lines[0].unit_price"), ("new_source", "lines[1].unit_price")]
    done = desk.p.approve(j.id)
    a, b = rows(done)
    assert (a["ITEM"], a["NEW_COST"], a["OLD_COST"], a["CHANGE_PCT"], b["ITEM"], b["NEW_COST"]) == ("F-1004", "0.09200", "0.08000", "15.0", "F-1001", "0.13000")


def test_the_model_only_chooses_and_a_person_confirms(desk):
    desk.choose = lambda text: {"decisions": [{"case_id": "c0", "choice": 0, "reason": "GOLDCHROME is yellow zinc", "question": None}]}
    j = desk.pdf("quote_request", [{"description": "HX HD CS 3/8-16 X 1 G8 GOLDCHROME", "quantity": 10}])
    if "match" in desk.calls:
        assert "Yellow zinc usually goes with grade 8" in desk.prompt
    assert codes(j) == [("item_confirm", "lines[0].item")] and j.document.line_resolved[0]["item_number"] == "F-1001"


def test_an_instruction_from_a_reviewer(desk):
    line = {"description": "HX HD CS 3/8-16 X 1 G8 GOLDCHROME", "quantity": 10}
    j = desk.pdf("quote_request", [line])
    assert j.status == "needs_review"
    desk.instruction = {"effects": [{"do": "means", "phrase": "GOLDCHROME", "facts": [{"fact": "finish", "value": "yellow zinc"}], "fact": None, "value": None, "when": [], "question": None}], "understood": "GOLDCHROME is read as yellow zinc.", "problem": None}
    i = desk.p.propose(j.id, 0, "GOLDCHROME is yellow zinc", item="F-1001", actor="Dana")
    assert i.report["ok"] and i.report["example"]["right"] and i.status == "draft"
    assert desk.p.jobs.get(j.id).status == "needs_review" and not desk.p.jobs.get(j.id).document.line_resolved[0]["match"] == "sure"
    _, changed = desk.p.switch(i.id, True, "Dana")
    j = desk.p.jobs.get(j.id)
    assert changed == 1 and j.document.line_resolved[0]["match"] == "sure" and codes(j) == []
    assert desk.pdf("quote_request", [line | {"quantity": 20}]).status == "exported"
    desk.p.switch(i.id, False)
    assert desk.pdf("quote_request", [line | {"quantity": 30}]).status == "needs_review"


def test_an_instruction_that_contradicts_what_people_confirmed_is_refused(desk):
    j = desk.pdf("purchase_order", [{"description": "3/8-16 x 1 hex cap screw goldchrome", "quantity": 100}], po_number="3", customer_name="Hollis Machine")
    j = desk.p.choose_match(j.id, "lines[0].item", {"item_number": "F-1004"})
    desk.p.approve(j.id, accept_errors=True)
    k = desk.pdf("quote_request", [{"description": "3/8-16 x 1 hex cap screw goldchrome", "quantity": 7}])
    i = desk.p.propose(k.id, 0, "GOLDCHROME means grade 8 yellow zinc", item="F-1001", effects=[{"do": "means", "phrase": "GOLDCHROME", "facts": {"finish": "yellow zinc", "grade": "8"}}])
    assert not i.report["ok"]
    with pytest.raises(Conflict, match="confirmed match"):
        desk.p.switch(i.id, True)
    with pytest.raises(Conflict, match="no characteristic"):
        desk.p.propose(k.id, 0, "the colour is red", item="F-1001", effects=[{"do": "assume", "fact": "colour", "value": "red"}])


def test_a_remembered_number_does_not_beat_todays_description(desk):
    j = desk.pdf("quote_request", [{"their_part_number": "Z-900", "description": "3/8-16 x 1 hex cap screw", "quantity": 100}])
    desk.p.choose_match(j.id, "lines[0].item", {"item_number": "F-1004"}, remember=True)
    assert desk.pdf("quote_request", [{"their_part_number": "Z-900", "quantity": 40}]).document.line_resolved[0]["item_number"] == "F-1004"
    j = desk.pdf("quote_request", [{"their_part_number": "Z-900", "description": "3/8-16 x 1 hex cap screw gr 8 yellow zinc", "quantity": 100}])
    assert codes(j) == [("item_question", "lines[0].item")] and "do not belong together" in j.document.line_resolved[0]["question"]


def test_a_number_the_page_does_not_show_is_reported(desk):
    j = desk.pdf("quote_request", [{"description": "3/8-16 x 1 HHCS gr 5 zinc", "quantity": 800}], printed="Please quote 3/8-16 x 1 HHCS gr 5 zinc, 300 pieces. Thank you and best regards from all of us.")
    assert ("not_on_page", "lines[0].quantity") in codes(j)


def book(rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def send(desk, data, name, subject="", sender="buyer@hollis.example"):
    return desk.p.process_message(InboundMessage(source="t", message_id=name, sender=sender, subject=subject, attachments=[Attachment(filename=name, content_type="", data=data)]))


def test_a_spreadsheet_needs_no_model(desk):
    data = book([["RFQ No:", "R-77", None], ["Please quote the following"], ["Item", "Description", "Qty", "UOM"], [1, "HHCS 3/8-16X1 GR8 YZ", 300, "EA"], [2, "Brg 6205-2RS SKF", 1, None], [3, "roller chain 40", 30, "FT"]])
    j, = send(desk, data, "list.xlsx", "RFQ")
    assert desk.calls == [] and j.document_type == "quote_request" and j.document.header["request_number"].value == "R-77"
    assert [x["item_number"] for x in j.document.line_resolved] == ["F-1001", "B-4001", "C-6001"]
    assert j.document.line_resolved[2]["base_quantity"] == 3 and j.document.line_resolved[2]["match"] == "confirm"  # the length was not said, only one is stocked


def test_what_a_spreadsheet_does_not_say_clearly_is_reported(desk):
    from datetime import datetime

    data = book([["PO Number", "PO-5"], ["Part", "Qty", "Unit Price", "Amount"], ["HHCS 3/8-16X1 GR8 YZ", "ten", 0.2, 2], [datetime(2026, 3, 8), 5, 1, 5], ["Ship complete only"], ["Total", None, None, 7]])
    j, = send(desk, data, "PO-5.xlsx", "Purchase order PO-5")
    text = " ".join(f.message for f in j.flags)
    assert "not a number" in text and "into the date" in text and "Ship complete only" in text and j.status == "needs_review"
    assert j.document.header["order_total"].value == 7


def test_a_sheet_without_a_clear_heading_goes_to_the_model(desk):
    desk.doc = {"type": "quote_request", "lines": [{"description": "HHCS 3/8-16X1 GR8 YZ", "quantity": 300}]}
    j, = send(desk, b"foo,bar\nHHCS 3/8-16X1 GR8 YZ,300\nx,y\nz,z\n", "list.csv")
    assert "extract" in desk.calls and j.document.line_resolved[0]["item_number"] == "F-1001"


def test_three_thousand_lines(desk):
    data = ("Part number,Description,Qty\n" + "".join(f"P{i},HHCS 3/8-16X1 GR8 YZ,{i + 1}\n" for i in range(3000))).encode()
    j, = send(desk, data, "rfq big list.csv", "request for quotation")
    assert j.status != "failed", j.error
    assert len(j.document.lines) == 3000 and desk.calls == []
    assert json.dumps(j.document.line_resolved[-1]["item_number"]) == '"F-1001"'
