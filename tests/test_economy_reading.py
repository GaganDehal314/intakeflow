"""Reading without the large model: words, learned forms, the word reader, embedded invoice data and the checks between them."""

from __future__ import annotations

import io
import random
from datetime import date, timedelta

import pytest
from conftest import ROOT, make_pipeline, text_pdf

from intakeflow import einvoice
from intakeflow import layouts as ly
from intakeflow.agents import reader as rd
from intakeflow.config import load_config
from intakeflow.models import Attachment, ExtractedDocument, FieldValue, InboundMessage
from intakeflow.words import as_text, document_words

ITEMS = [("RM-STL-14GA", "Cold rolled steel sheet 14ga", 48.5), ("RM-STL-16GA", "Cold rolled steel sheet 16ga", 41.25), ("RM-ANG-02", "Angle bar 2 inch", 17.4),
         ("RM-TUB-15", "Square tube 1.5 inch", 22.1), ("RM-PLT-38", "Plate 3/8 inch hot rolled", 96.0)]
STREET = {"name": None, "line1": "900 Foundry Rd", "line2": None, "city": "Gary", "state": "IN", "postal_code": "46402", "country": None}


def money(v: float) -> str:
    return f"{v:,.2f}"


def invoice(n: int, title: str = "INVOICE", more: str = "") -> tuple[bytes, dict]:
    """One supplier's form, filled in differently for every n. `more` is printed above the lines."""
    r = random.Random(n)
    day, rows = date(2026, 11, 2) + timedelta(days=n), []
    for code, text, price in r.sample(ITEMS, r.randint(2, 4)):
        qty = r.randint(5, 180)
        rows.append({"vendor_item_number": code, "description": text, "quantity": qty, "unit_price": price, "amount": None})  # the form prints none
    sub = round(sum(x["quantity"] * x["unit_price"] for x in rows), 2)
    tax, freight = round(sub * 0.07, 2), float(r.randint(40, 200))
    head = {"invoice_number": str(88000 + n * 7), "invoice_date": day.isoformat(), "due_date": (day + timedelta(days=30)).isoformat(), "vendor_name": "Allied Steel Distributors Inc",
            "remit_to": STREET, "po_number": str(4500010 + n), "payment_terms": "Net 30", "subtotal": sub, "tax_amount": tax, "freight_amount": freight, "total_due": round(sub + tax + freight, 2)}
    us = lambda d: date.fromisoformat(d).strftime("%m/%d/%Y")  # noqa: E731
    page = ["Allied Steel Distributors Inc", f"||||{title}", "900 Foundry Rd", "Gary, IN 46402", "",
            f"Invoice No:|{head['invoice_number']}||Invoice Date:|{us(head['invoice_date'])}", f"Your Order:|{head['po_number']}||Due Date:|{us(head['due_date'])}",
            f"Terms:|{head['payment_terms']}", more, "Item|Description||Quantity|Price"]
    page += [f"{x['vendor_item_number']}|{x['description']}||{x['quantity']}|{money(x['unit_price'])}" for x in rows]
    page += [f"|||Subtotal|{money(sub)}", f"|||Sales Tax|{money(tax)}", f"|||Freight|{money(freight)}", f"|||Amount Due|{money(head['total_due'])}", "Please pay by check or bank transfer"]
    return text_pdf("\n".join(page)), {"header": head, "lines": rows}


@pytest.fixture(scope="module")
def dt():
    return load_config(ROOT / "src/intakeflow/templates/invoice/config.yaml").doc_type("vendor_invoice")


def as_document(dt, values: dict) -> ExtractedDocument:
    return ExtractedDocument(document_type=dt.name, header={f.name: FieldValue(value=values["header"].get(f.name)) for f in dt.header_fields},
                             lines=[{f.name: FieldValue(value=row.get(f.name)) for f in dt.line_item_fields} for row in values["lines"]])


def sample(dt, n: int, **kw) -> ly.Sample:
    pdf, values = invoice(n, **kw)
    return ly.Sample(document_words(pdf), as_document(dt, values), str(n))


@pytest.fixture(scope="module")
def form(dt):
    return ly.learn(dt, [sample(dt, n) for n in range(1, 6)])  # with three and four lines: what only looks fixed is told apart


IMPORTANT = {"line.quantity", "line.unit_price", "header.po_number"}


# ----------------------------------------------------------------- rules


def test_a_learned_form_is_read_without_a_model(dt, form):
    assert ly.can_read(form), form["open"]
    for n in range(20, 40):
        s = sample(dt, n)
        assert ly.reproduces(dt, form, [s]) is None


def test_rules_decline_what_they_have_not_seen(dt, form):
    changed = document_words(invoice(50, more="NOTE: prices include a surcharge of 4%")[0])
    with pytest.raises(ly.Declined, match="not seen before"):
        ly.read(dt, form, changed)
    pdf, _ = invoice(51)
    other = document_words(text_pdf("Some other supplier\nBill 17\nTotal|12.00"))
    with pytest.raises(ly.Declined):
        ly.read(dt, form, other)


def test_a_learned_sum_that_does_not_hold_stops_the_rules(dt, form):
    s = sample(dt, 60)
    for ln in s.words.lines:
        if ln.text().startswith("Freight"):
            ln.words[-1].text = "999.00"
    with pytest.raises(ly.Declined):
        ly.read(dt, form, s.words)


def test_forms_are_told_apart(dt):
    other = "Kestrel Bearings Ltd\nTax Document|Page 1\nDocument|K-{n}|Issued|{n} Dec 2026\nRef|Goods|Pieces|Each|Sum\nB-{n}|Ball bearing|{n}|2.00|{n}.00\nPayable within ten days|||Balance|{n}.00"
    odd = [ly.Sample(document_words(text_pdf(other.replace("{n}", str(n)))), as_document(dt, {"header": {"invoice_number": f"K-{n}", "total_due": float(n)}, "lines": []}), f"k{n}") for n in (11, 14, 17)]
    known = rd.build(dt, [sample(dt, 1), odd[0], sample(dt, 2), odd[1], sample(dt, 3), odd[2]], use_tagger=False)
    assert [len(f.samples) for f in known.forms] == [3, 3]
    assert rd.recognize(known, sample(dt, 9).words).name == "1"
    assert rd.recognize(known, document_words(text_pdf(other.replace("{n}", "23")))).name == "k11"
    assert rd.recognize(known, document_words(text_pdf("A letter\nabout nothing in particular"))) is None


def test_hints_say_where_things_are(form):
    text = ly.hints(form)
    assert 'invoice_number: after "invoice no"' in text.lower()
    assert "printed as 03/25/2026 for 25 March 2026" in text
    assert "line items: under the headings" in text and "were read as" in text
    assert ly.hints(None) == ""


# ----------------------------------------------------------------- words


def test_text_keeps_its_columns(dt):
    text = as_text(sample(dt, 3).words)
    row = next(x for x in text.splitlines() if "Invoice No" in x)
    assert "Invoice No:  " in row and "  Invoice Date:" in row


def test_a_scan_with_hidden_text_is_not_taken_for_a_clean_file():
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 792))
    c.drawImage(ImageReader(Image.new("L", (850, 1100), 240)), 0, 0, 612, 792)
    t = c.beginText(60, 700)
    t.setTextRenderMode(3)  # invisible, as scanners write it
    t.textLine("Invoice N0: 1Z345 from a scanner that guessed")
    c.drawText(t)
    c.save()
    assert document_words(buf.getvalue()).source == "ocr"
    assert document_words(invoice(1)[0]).source == "text"


# ----------------------------------------------------------------- the word reader


def test_the_word_reader_finds_the_values_of_a_new_document(dt):
    pytest.importorskip("sklearn")
    from intakeflow.tagger import Tagger

    t = Tagger.train(dt, [(s.words, s.document) for s in (sample(dt, n) for n in range(1, 11))])
    good = total = 0
    for n in range(20, 26):
        s = sample(dt, n)
        got = t.read(dt, s.words)
        assert len(got.lines) == len(s.document.lines)
        for name in ("invoice_number", "invoice_date", "due_date", "po_number", "total_due"):
            total += 1
            good += ly.same_value(dt_field(dt, name).type, got.header[name].value, s.document.header[name].value)
    assert good >= total - 2


def dt_field(dt, name):
    return next(f for f in (*dt.header_fields, *dt.line_item_fields) if f.name == name)


# ----------------------------------------------------------------- doubts


def small_answer(values: dict, **more) -> dict:
    return {"header": dict(values["header"]), "line_items": [dict(x) for x in values["lines"]], "unsure": [], "problems": [], **more}


def found(dt, form, answer, words, second=None) -> str:
    return " | ".join(rd.doubts(dt, rd.to_document(dt, answer, words), words, answer, form, IMPORTANT, second))


def test_a_correct_small_reading_is_confirmed(dt, form):
    pdf, values = invoice(70)
    assert found(dt, form, small_answer(values), document_words(pdf)) == ""


@pytest.mark.parametrize("change, reason", [
    (lambda a: a["header"].update(invoice_number="12345678"), "invoice_number was not found"),
    (lambda a: a["header"].update(total_due=None), "total_due is missing"),
    (lambda a: a["header"].update(total_due=a["header"]["subtotal"]), "total"),
    (lambda a: a["header"].update(invoice_date=a["header"]["due_date"]), "invoice_date: the form's usual place says otherwise"),
    (lambda a: a["line_items"].pop(), "lines"),
    (lambda a: a["line_items"][0].update(quantity=77777), "line 1: quantity was not found"),
    (lambda a: a.update(line_items=[]), "no lines"),
    (lambda a: a["unsure"].append("header.total_due"), "unsure"),
    (lambda a: a["unsure"].append("line_items[0].quantity"), "unsure"),
])
def test_a_wrong_small_reading_is_doubted(dt, form, change, reason):
    pdf, values = invoice(71)
    answer = small_answer(values)
    change(answer)
    assert reason in found(dt, form, answer, document_words(pdf))


def test_remarks_and_unimportant_fields_raise_no_doubt(dt, form):
    pdf, values = invoice(72)
    assert found(dt, form, small_answer(values, problems=["Totals add up"], unsure=["header.payment_terms"]), document_words(pdf)) == ""


def test_an_unknown_form_is_a_doubt_in_itself(dt):
    pdf, values = invoice(73)
    assert found(dt, None, small_answer(values), document_words(pdf)) == "a form that was not learned yet"


def test_the_next_column_is_cut_off_a_name(dt):
    words = document_words(text_pdf("Local News|7:00 AM-8:00 AM\nLate|Movie\nA page with enough words on it to count as text"))
    f = dt_field(dt, "description")
    at = rd._Finder(words)
    assert at.one_column(f, "Local News 7:00 AM-8:00 AM") == "Local News"
    assert at.one_column(f, "Late Movie") == "Late Movie" and at.crosses(f, "Late Movie")
    assert not at.crosses(f, "Local News")


def test_the_second_reader_is_compared_by_value_not_by_line(dt, form):
    pdf, values = invoice(74)
    words, second = document_words(pdf), as_document(dt, values)
    for row in (second.header, *second.lines):
        for v in row.values():
            v.confidence = 0.99
    assert found(dt, form, small_answer(values), words, second) == ""
    second.lines.reverse()
    assert found(dt, form, small_answer(values), words, second) == ""
    second.lines[0]["quantity"].value = 4242
    text = found(dt, form, small_answer(values), words, second)
    assert "also found quantity 4242.00" in text and "for quantity" in text
    second.lines[0]["quantity"].confidence = 0.4
    assert "also found" not in found(dt, form, small_answer(values), words, second)


def test_two_models_agree_or_not(dt):
    _, values = invoice(75)
    a, b = as_document(dt, values), as_document(dt, values)
    assert rd.differences(dt, a, b) == []
    b.header["vendor_name"].value = "Allied Steel Distributors"
    assert rd.differences(dt, a, b) == []
    b.header["po_number"].value, b.lines[1]["quantity"].value = "45000", None
    assert rd.differences(dt, a, b) == ["po_number", "line 2: quantity"]
    b.lines.pop()
    assert "lines against" in rd.differences(dt, a, b)[0]


def test_two_models_that_find_nothing_settle_nothing(dt):
    _, values = invoice(76)
    values["header"]["invoice_date"] = None
    a, b = as_document(dt, values), as_document(dt, values)
    assert rd.differences(dt, a, b) == [] and rd.unsettled(dt, a, b) == ["invoice_date is missing"]


def test_a_field_the_form_always_has_is_missed(dt, form):
    pdf, values = invoice(77)
    values["header"]["payment_terms"] = None
    assert "payment_terms is empty, but this form always had it" in found(dt, form, small_answer(values), document_words(pdf))


def test_a_notice_stands_on_its_own(dt):
    usual = [sample(dt, 1)]
    assert rd.notices(document_words(invoice(2, title="DUPLICATE INVOICE")[0]), usual) == ["duplicate"]
    assert rd.notices(document_words(invoice(2, more="Orders may be cancelled in writing within ten days of receipt")[0]), usual) == []
    assert rd.notices(document_words(invoice(2, title="DUPLICATE INVOICE")[0]), [sample(dt, 1, title="DUPLICATE INVOICE")]) == []


def test_a_contract_with_later_changes_is_noticed(dt):
    assert rd.notices(document_words(invoice(2, title="SUMMARY OF CHANGES")[0]), []) == ["summary of changes"]


def test_a_value_left_out_beside_its_label_is_noticed(dt):
    """Two small models once both passed over a box that read "Various"."""
    boxed = "2. ORDER NO.|3. DATE|4. PO REQ. NO.|5. PRIORITY\nN0017422|2022 JUL 29|{po}|DO-C9\nA page with enough words on it to count as text"
    empty = rd.to_document(dt, {"header": {}, "line_items": []})
    assert any("po_number is empty, but the page has 'Various'" in x for x in rd.left_out(dt, empty, document_words(text_pdf(boxed.format(po="Various")))))
    values = {"header": {"po_number": "Various"}, "line_items": []}
    assert not any("po_number" in x for x in rd.left_out(dt, rd.to_document(dt, values), document_words(text_pdf(boxed.format(po="Various")))))
    next_label = document_words(text_pdf("PO Number:|Invoice Date:\nA page with enough words on it to count as text"))
    assert not any("po_number" in x for x in rd.left_out(dt, empty, next_label))


def test_a_gap_cannot_be_settled_by_two_models(dt):
    _, values = invoice(78)
    a, b = as_document(dt, values), as_document(dt, values)
    assert rd.unsettled(dt, a, b) == [] and rd.unsettled(dt, a, b, ["po_number is empty"]) == ["po_number is empty"]


def test_only_types_with_yes_no_fields_get_the_rule(dt):
    from intakeflow.config import FieldDef

    assert "boolean field is false" not in rd.short_system("Acme", dt)
    with_mark = dt.model_copy(update={"line_item_fields": [*dt.line_item_fields, FieldDef(name="hazmat", type="boolean", description="Marked as hazardous")]})
    assert "A boolean field is false when nothing on the document marks it" in rd.short_system("Acme", with_mark)


# ----------------------------------------------------------------- embedded invoice data


def cii(values: dict, total: float | None = None) -> bytes:
    h = values["header"]
    d = lambda s: f'<udt:DateTimeString format="102">{s.replace("-", "")}</udt:DateTimeString>'  # noqa: E731
    lines = "".join(f"""<ram:IncludedSupplyChainTradeLineItem><ram:AssociatedDocumentLineDocument><ram:LineID>{i}</ram:LineID></ram:AssociatedDocumentLineDocument>
<ram:SpecifiedTradeProduct><ram:SellerAssignedID>{x['vendor_item_number']}</ram:SellerAssignedID><ram:Name>{x['description']}</ram:Name></ram:SpecifiedTradeProduct>
<ram:SpecifiedLineTradeAgreement><ram:NetPriceProductTradePrice><ram:ChargeAmount>{x['unit_price']}</ram:ChargeAmount></ram:NetPriceProductTradePrice></ram:SpecifiedLineTradeAgreement>
<ram:SpecifiedLineTradeDelivery><ram:BilledQuantity unitCode="H87">{x['quantity']}</ram:BilledQuantity></ram:SpecifiedLineTradeDelivery></ram:IncludedSupplyChainTradeLineItem>""" for i, x in enumerate(values["lines"], 1))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100" xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100" xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
<rsm:ExchangedDocument><ram:ID>{h['invoice_number']}</ram:ID><ram:IssueDateTime>{d(h['invoice_date'])}</ram:IssueDateTime></rsm:ExchangedDocument>
<rsm:SupplyChainTradeTransaction>{lines}<ram:ApplicableHeaderTradeAgreement><ram:SellerTradeParty><ram:Name>{h['vendor_name']}</ram:Name></ram:SellerTradeParty>
<ram:BuyerOrderReferencedDocument><ram:IssuerAssignedID>{h['po_number']}</ram:IssuerAssignedID></ram:BuyerOrderReferencedDocument></ram:ApplicableHeaderTradeAgreement>
<ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>USD</ram:InvoiceCurrencyCode><ram:SpecifiedTradePaymentTerms><ram:DueDateDateTime>{d(h['due_date'])}</ram:DueDateDateTime></ram:SpecifiedTradePaymentTerms>
<ram:SpecifiedTradeSettlementHeaderMonetarySummation><ram:TaxBasisTotalAmount>{h['subtotal']}</ram:TaxBasisTotalAmount><ram:TaxTotalAmount currencyID="USD">{h['tax_amount']}</ram:TaxTotalAmount>
<ram:DuePayableAmount>{total or h['total_due']}</ram:DuePayableAmount></ram:SpecifiedTradeSettlementHeaderMonetarySummation></ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction></rsm:CrossIndustryInvoice>""".encode()


def with_xml(pdf: bytes, xml: bytes, name: str = "factur-x.xml") -> bytes:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    doc.new_attachment(name).set_data(xml)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_embedded_invoice_data_is_read_and_compared_with_the_page(dt):
    pdf, values = invoice(80)
    file = with_xml(pdf, cii(values))
    doc = einvoice.read(dt, einvoice.embedded_xml(file))
    for name in ("invoice_number", "invoice_date", "due_date", "vendor_name", "po_number", "subtotal", "tax_amount", "total_due"):
        assert doc.header[name].value == values["header"][name], name
    assert [x["quantity"].value for x in doc.lines] == [x["quantity"] for x in values["lines"]]
    assert einvoice.differs(dt, doc, document_words(pdf)) == []
    other = einvoice.read(dt, cii(values, total=1.23))
    assert einvoice.differs(dt, other, document_words(pdf)) == ["total_due 1.23 is in the embedded invoice data but not on the page"]


def test_what_is_no_invoice_data_is_ignored(dt):
    pdf, values = invoice(81)
    assert einvoice.embedded_xml(pdf) is None
    assert einvoice.embedded_xml(with_xml(pdf, b"<a/>", "notes.xml")) is None
    assert einvoice.embedded_xml(b"not a pdf") is None
    assert einvoice.read(dt, b"<a/>") is None and einvoice.read(dt, b"<broken") is None
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>' + cii(values).split(b"?>", 1)[1]
    assert einvoice.read(dt, bomb) is None
    assert einvoice.read(dt, cii(values).replace(values["header"]["invoice_number"].encode(), b"")) is None  # a required field


# ----------------------------------------------------------------- in the pipeline


class Models:
    """Small and large model with separate answers; `small` and `second` may be wrong on purpose."""

    def __init__(self):
        self.calls: list[str] = []
        self.small = self.second = self.full = None

    def __call__(self, task, system, content, schema):
        self.calls.append(task)
        if task == "classify":
            return {"attachments": [{"index": 0, "is_target": True, "document_type": "vendor_invoice", "confidence": 0.99, "reason": "test"}], "email_summary": ""}
        if task == "read":
            if isinstance(self.small, Exception):
                raise self.small
            return small_answer(self.small if self.calls.count("read") == 1 else self.second or self.small)
        if task == "extract":
            cell = lambda v: {"value": v, "confidence": 0.98 if v is not None else 0, "page": None, "evidence": None}  # noqa: E731
            return {"header": {k: cell(self.full["header"].get(k)) for k in schema["properties"]["header"]["properties"]}, "ambiguities": [], "document_notes": "",
                    "line_items": [{k: cell(row.get(k)) for k in schema["properties"]["line_items"]["items"]["properties"]} for row in self.full["lines"]]}
        raise AssertionError(task)


def economy(raw: dict) -> None:
    raw["agents"] = {**(raw.get("agents") or {}), "reading": "economy"}
    raw["rules"] = []
    raw["reference"] = {"tables": {}, "matchers": []}
    raw["review"] = {"mode": "auto"} if "mode" in (raw.get("review") or {}) else {}
    for out in raw["outputs"].values():
        out["columns"] = [{"name": "NO", "source": "header.invoice_number", "record_types": ["H"]}, {"name": "TOTAL", "source": "header.total_due", "record_types": ["H"]},
                          {"name": "QTY", "source": "line.quantity", "record_types": ["L"]}]
        out["filename"] = "{header.invoice_number}.csv"


def send(p, models, n: int, pdf: bytes | None = None, small=None, second=None):
    made, values = invoice(n)
    models.calls, models.small, models.second, models.full = [], small or values, second, values
    [job] = p.process_message(InboundMessage(source="upload", message_id=f"m{n}", attachments=[Attachment(filename="i.pdf", content_type="application/pdf", data=pdf or made)]))
    return job


def values_of(job) -> dict:
    return {"invoice_number": job.document.header["invoice_number"].value, "total_due": job.document.header["total_due"].value, "quantity": [x["quantity"].value for x in job.document.lines]}


def expected(n: int) -> dict:
    v = invoice(n)[1]
    return {"invoice_number": v["header"]["invoice_number"], "total_due": v["header"]["total_due"], "quantity": [x["quantity"] for x in v["lines"]]}


@pytest.fixture
def economical(tmp_path):
    models = Models()
    return make_pipeline(tmp_path, "invoice", models, economy), models


def test_the_first_documents_need_two_models_and_later_ones_none(economical):
    p, models = economical
    first = send(p, models, 1)
    assert models.calls == ["classify", "read", "read"]  # a new form: the second small reading settles it
    assert first.meta["reading"]["by"] == "claude-haiku-5-5 and claude-sonnet-5-6"
    assert first.status == "exported", first.flags
    p.learn_forms()
    assert send(p, models, 2).meta["reading"]["form"] is None  # nobody checked the first one, so it teaches nothing

    for n in (1, 2):
        [job] = [j for j in p.jobs.list() if j.document.header["invoice_number"].value == expected(n)["invoice_number"]]
        job.meta["approved_by"] = "gagan"
        p.jobs.save(job)
    p.learn_forms()
    third = send(p, models, 3)
    assert models.calls == ["classify", "read"] and third.meta["reading"]["by"] == "claude-haiku-5-5"
    third.meta["approved_by"] = "gagan"
    p.jobs.save(third)
    p.learn_forms()
    fourth = send(p, models, 4)
    assert fourth.meta["reading"]["by"] in ("rules", "claude-haiku-5-5")
    for n in range(5, 9):
        assert values_of(send(p, models, n)) == expected(n)


def test_when_the_small_models_differ_the_full_reading_decides(economical):
    p, models = economical
    wrong = invoice(5)[1]
    wrong["header"]["total_due"] = wrong["header"]["subtotal"]
    job = send(p, models, 5, small=wrong, second=invoice(5)[1])
    assert models.calls == ["classify", "read", "read", "extract"]
    assert values_of(job) == expected(5)
    assert job.meta["reading"]["by"] == "full" and job.meta["reading"]["differences"] == ["total_due"]


def test_a_failing_small_model_means_the_full_reading(economical):
    p, models = economical
    pdf, values = invoice(6)
    job = send(p, models, 6, small=RuntimeError("overloaded"))
    assert models.calls[-1] == "extract" and values_of(job) == expected(6)
    assert "overloaded" in job.meta["reading"]["doubts"][0]


def test_embedded_data_needs_no_reading_at_all(economical):
    p, models = economical
    pdf, values = invoice(7)
    job = send(p, models, 7, pdf=with_xml(pdf, cii(values)))
    assert models.calls == ["classify"] and job.meta["reading"]["by"] == "embedded data"
    assert values_of(job) == expected(7)
    pdf, values = invoice(8)
    job = send(p, models, 8, pdf=with_xml(pdf, cii(values, total=5.0)))
    assert models.calls == ["classify", "extract"] and values_of(job) == expected(8)


def test_full_reading_stays_the_default(tmp_path):
    models = Models()

    def plain(raw):
        economy(raw)
        del raw["agents"]["reading"]

    p = make_pipeline(tmp_path, "invoice", models, plain)
    job = send(p, models, 9)
    assert models.calls == ["classify", "extract"] and job.meta["reading"] == {"by": "full"}


def test_only_trusted_readings_teach():
    from intakeflow.models import Job

    job = lambda **m: Job(id="1", tenant="t", source="upload", message_id="m", sha256="x", filename="f", meta=m)  # noqa: E731
    assert rd.teaches(job()) and rd.teaches(job(reading={"by": "full"}))
    assert not rd.teaches(job(reading={"by": "claude-haiku-5-5"}))
    assert rd.teaches(job(reading={"by": "claude-haiku-5-5"}, approved_by="a@b.c"))
