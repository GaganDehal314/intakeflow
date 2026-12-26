"""ZUGFeRD / Factur-X: a normal PDF invoice that carries all its values as XML. Reading them needs no model.

The XML follows the EN 16931 standard (CII syntax). Its values are placed in the document type's fields by field name,
so a configuration that uses the common names below needs no change. What the XML says is still compared with the
page, because the two are made by the sender's software and can differ; the page is what a person would have booked.
"""

from __future__ import annotations

import re
from typing import Any
from xml.etree import ElementTree

from . import layouts as ly
from .config import DocumentType, FieldDef
from .models import ExtractedDocument, FieldValue, is_empty
from .words import DocumentWords

NAMES = ("factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml", "cii.xml")
MAX_BYTES = 20_000_000
UNITS = {"C62": "pcs", "H87": "pcs", "EA": "each", "KGM": "kg", "GRM": "g", "TNE": "t", "MTR": "m", "MTK": "m2", "MTQ": "m3", "LTR": "l", "HUR": "h", "DAY": "day", "SET": "set", "XPK": "pack", "XBX": "box", "PR": "pair"}

_HEAD = "ExchangedDocument/"
_DEAL = "SupplyChainTradeTransaction/ApplicableHeaderTradeSettlement/"
_AGREE = "SupplyChainTradeTransaction/ApplicableHeaderTradeAgreement/"
_SUM = _DEAL + "SpecifiedTradeSettlementHeaderMonetarySummation/"
HEADER: dict[str, list[str]] = {
    "invoice_number": [_HEAD + "ID"],
    "invoice_date": [_HEAD + "IssueDateTime/DateTimeString"],
    "due_date": [_DEAL + "SpecifiedTradePaymentTerms/DueDateDateTime/DateTimeString"],
    "vendor_name": [_AGREE + "SellerTradeParty/Name"],
    "vendor_vat_id": [_AGREE + "SellerTradeParty/SpecifiedTaxRegistration/ID"],
    "po_number": [_AGREE + "BuyerOrderReferencedDocument/IssuerAssignedID"],
    "delivery_note": ["SupplyChainTradeTransaction/ApplicableHeaderTradeDelivery/DeliveryNoteReferencedDocument/IssuerAssignedID",
                      "SupplyChainTradeTransaction/ApplicableHeaderTradeDelivery/DespatchAdviceReferencedDocument/IssuerAssignedID"],
    "currency": [_DEAL + "InvoiceCurrencyCode"],
    "payment_terms": [_DEAL + "SpecifiedTradePaymentTerms/Description"],
    "subtotal": [_SUM + "TaxBasisTotalAmount"],
    "tax_amount": [_SUM + "TaxTotalAmount"],
    "tax_pct": [_DEAL + "ApplicableTradeTax/RateApplicablePercent"],
    "total_due": [_SUM + "DuePayableAmount", _SUM + "GrandTotalAmount"],
}
LINE: dict[str, list[str]] = {
    "line_number": ["AssociatedDocumentLineDocument/LineID"],
    "order_line": ["SpecifiedLineTradeAgreement/BuyerOrderReferencedDocument/LineID"],
    "vendor_item_number": ["SpecifiedTradeProduct/SellerAssignedID"],
    "item_number": ["SpecifiedTradeProduct/BuyerAssignedID"],
    "description": ["SpecifiedTradeProduct/Name"],
    "quantity": ["SpecifiedLineTradeDelivery/BilledQuantity"],
    "uom": ["SpecifiedLineTradeDelivery/BilledQuantity@unitCode"],
    "unit_price": ["SpecifiedLineTradeAgreement/NetPriceProductTradePrice/ChargeAmount"],
    "price_unit": ["SpecifiedLineTradeAgreement/NetPriceProductTradePrice/BasisQuantity"],
    "amount": ["SpecifiedLineTradeSettlement/SpecifiedTradeSettlementLineMonetarySummation/LineTotalAmount"],
}
SAME = {"supplier_name": "vendor_name", "supplier_vat_id": "vendor_vat_id", "vendor_tax_id": "vendor_vat_id", "net_total": "subtotal", "vat_amount": "tax_amount", "vat_pct": "tax_pct",
        "total": "total_due", "grand_total": "total_due", "invoice_total": "total_due", "gross_total": "total_due", "supplier_item_number": "vendor_item_number", "unit": "uom"}
# One XML value can only stand for the field if there is one of it on the invoice.
SINGLE = {"tax_pct", "due_date"}


def embedded_xml(pdf: bytes) -> bytes | None:
    """The invoice XML inside a PDF, if it has one."""
    import pypdfium2 as pdfium

    from .pdf import _PDFIUM

    with _PDFIUM:
        try:
            doc = pdfium.PdfDocument(pdf)
        except pdfium.PdfiumError:
            return None
        try:
            for i in range(doc.count_attachments()):
                a = doc.get_attachment(i)
                if a.get_name().lower().rsplit("/", 1)[-1] in NAMES:
                    data = bytes(a.get_data())
                    return data if len(data) <= MAX_BYTES else None
        finally:
            doc.close()
    return None


def _tree(xml: bytes) -> ElementTree.Element | None:
    if re.search(rb"<!(DOCTYPE|ENTITY)", xml, re.I) or b"\x00" in xml:  # no invoice needs them, attacks do
        return None
    try:
        root = ElementTree.fromstring(xml)  # noqa: S314 - document types and entities are refused above
    except ElementTree.ParseError:
        return None
    for el in root.iter():  # names without their namespaces: ZUGFeRD 2 and Factur-X share them
        el.tag = str(el.tag).rsplit("}", 1)[-1]
    return root if root.tag == "CrossIndustryInvoice" else None


def _get(el: ElementTree.Element, paths: list[str], single: bool = False) -> str | None:
    for path in paths:
        path, _, attr = path.partition("@")
        hits = el.findall(path)
        if not hits or (single and len({(h.text or "").strip() for h in hits}) > 1):
            continue
        text = hits[0].get(attr) if attr else hits[0].text
        if text and text.strip():
            return text.strip()
    return None


def _typed(f: FieldDef, name: str, raw: str | None) -> Any:
    if raw is None:
        return None
    if f.type in ("number", "integer"):
        try:
            return int(float(raw)) if f.type == "integer" else float(raw)
        except ValueError:
            return None
    if f.type == "date":
        m = re.fullmatch(r"(\d{4})-?(\d\d)-?(\d\d).*", raw)
        return "-".join(m.groups()) if m else None
    return UNITS.get(raw, raw) if name == "uom" else raw


def read(dt: DocumentType, xml: bytes) -> ExtractedDocument | None:
    """The document type's fields from the XML. None if it is no such invoice, or a required field is not in it."""
    root = _tree(xml)
    if root is None:
        return None
    doc = ExtractedDocument(document_type=dt.name)

    def take(el: ElementTree.Element, f: FieldDef, table: dict[str, list[str]]) -> FieldValue:
        name = SAME.get(f.name, f.name)
        raw = _get(el, table[name], name in SINGLE) if name in table else None
        v = _typed(f, name, raw)
        return FieldValue(value=v, confidence=0.99 if v is not None else 0.95, evidence=raw)

    doc.header = {f.name: take(root, f, HEADER) for f in dt.header_fields}
    for item in root.findall("SupplyChainTradeTransaction/IncludedSupplyChainTradeLineItem"):
        doc.lines.append({f.name: take(item, f, LINE) for f in dt.line_item_fields})
    doc.line_resolved = [{} for _ in doc.lines]
    if any(f.required and is_empty(doc.header[f.name].value) for f in dt.header_fields):
        return None
    if dt.line_item_fields and (not doc.lines or any(f.required and is_empty(row[f.name].value) for row in doc.lines for f in dt.line_item_fields)):
        return None
    return doc


def unread(dt: DocumentType, table: str = "header") -> list[str]:
    """Fields of a document type that the XML has no place for."""
    fields, known = (dt.header_fields, HEADER) if table == "header" else (dt.line_item_fields, LINE)
    return [f.name for f in fields if SAME.get(f.name, f.name) not in known]


def differs(dt: DocumentType, doc: ExtractedDocument, words: DocumentWords) -> list[str]:
    """Header numbers and amounts of the XML that are not printed on the page."""
    if words.source == "none":
        return ["the page has no text to compare the embedded values with"]
    figures = {round(abs(n), 2) for ln in words.lines for comma in (False, True) for n in ly.numbers(ln.text(), comma)}
    flat = ly.norm(words.text)
    out = []
    for f in dt.header_fields:
        name, v = SAME.get(f.name, f.name), doc.header[f.name].value
        if is_empty(v):
            continue
        if (name in ("invoice_number", "po_number") and ly.norm(v) not in flat) or (name in ("subtotal", "tax_amount", "total_due") and round(abs(float(v)), 2) not in figures):
            out.append(f"{f.name} {v} is in the embedded invoice data but not on the page")
    return out
