"""Generate sample purchase orders for demos and tests.

    python -m intakeflow.samples out_dir/

Produces:
  po_midwest_clean.pdf       system-generated PO (text layer)
  po_greatlakes_fax.pdf      fax: cover sheet + upside-down scanned PO (no text layer)
  po_summit_fax.tiff         multi-page fax TIFF
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def _po_page(c: canvas.Canvas, po: dict) -> None:
    w, h = letter
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, h - 50, po["buyer_company"])
    c.setFont("Helvetica", 9)
    c.drawString(40, h - 64, po["buyer_address"])
    c.setFont("Helvetica-Bold", 20)
    c.drawRightString(w - 40, h - 50, "PURCHASE ORDER")
    c.setFont("Helvetica", 10)
    c.drawRightString(w - 40, h - 68, f"PO Number: {po['po_number']}")
    c.drawRightString(w - 40, h - 82, f"Date: {po['date']}")
    y = h - 120
    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, y, "Vendor:")
    c.drawString(220, y, "Bill To:")
    c.drawString(400, y, "Ship To:")
    c.setFont("Helvetica", 9)
    for i, (a, b, d) in enumerate(zip(po["vendor"], po["bill_to"], po["ship_to"])):
        c.drawString(40, y - 14 - 12 * i, a)
        c.drawString(220, y - 14 - 12 * i, b)
        c.drawString(400, y - 14 - 12 * i, d)
    y -= 80
    c.drawString(40, y, f"Ship Via: {po['ship_via']}    Freight: {po['freight']}    Required Date: {po['required']}")
    y -= 14
    c.drawString(40, y, f"Buyer: {po['buyer']}    Terms: {po['terms']}")
    y -= 26
    cols = [40, 70, 160, 250, 420, 460, 500, 545]
    c.setFont("Helvetica-Bold", 9)
    for x, t in zip(cols, ["Ln", "Our Part #", "Vendor Item", "Description", "Qty", "UOM", "Price", "Ext"]):
        c.drawString(x, y, t)
    c.setFont("Helvetica", 9)
    total = 0.0
    for i, ln in enumerate(po["lines"], 1):
        y -= 16
        ext = ln[3] * ln[5]
        total += ext
        for x, t in zip(cols, [str(i), ln[0], ln[1], ln[2], f"{ln[3]:g}", ln[4], f"{ln[5]:.2f}", f"{ext:.2f}"]):
            c.drawString(x, y, t)
    y -= 26
    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(w - 40, y, f"Subtotal: {total:,.2f}")
    y -= 30
    c.setFont("Helvetica", 8)
    c.drawString(40, y, po.get("notes", ""))


MIDWEST = {
    "buyer_company": "Midwest Industrial Supply, Inc.",
    "buyer_address": "4200 West Lake Street, Chicago, IL 60624 · (312) 555-0144",
    "po_number": "4500-7781",
    "date": "11/10/2026",
    "vendor": ["Example Manufacturing Co", "100 Factory Way", "Peoria, IL 61602", ""],
    "bill_to": ["Midwest Industrial Supply", "4200 West Lake Street", "Chicago, IL 60624", ""],
    "ship_to": ["Midwest Industrial - Joliet", "2101 Mound Road, Dock 4", "Joliet, IL 60436", ""],
    "ship_via": "UPS Ground",
    "freight": "Third Party - UPS Acct 8X4V22",
    "required": "12/01/2026",
    "buyer": "Dana Ruiz",
    "terms": "Net 30",
    "lines": [
        ("MIS-77812", "HX-1420-ZP", "1/4-20 x 2 hex bolt ZP", 500, "EACH", 0.38),
        ("MIS-77813", "", "1/4-20 hex nut SS", 2, "Box", 16.50),
        ("", "77-200L", "Nitrile gloves L 100ct", 10, "BX", 12.95),
        ("", "ZZ-999", "Safety glasses clear", 12, "EA", 3.10),
    ],
    "notes": "Deliver Mon-Fri 7am-3pm. Liftgate required. Reference PO on all paperwork.",
}

GREAT_LAKES = {
    "buyer_company": "GREAT LAKES FAB",
    "buyer_address": "1550 Commerce Pkwy, Toledo OH 43612",
    "po_number": "GL-20931",
    "date": "11/09/2026",
    "vendor": ["Example Manufacturing", "", "", ""],
    "bill_to": ["Great Lakes Fabrication", "1550 Commerce Parkway", "Toledo OH 43612", ""],
    "ship_to": ["GLF Plant 2", "3300 Airport Highway", "Toledo OH 43614", ""],
    "ship_via": "Best Way",
    "freight": "Prepaid & Add",
    "required": "ASAP",
    "buyer": "M. Kowalski",
    "terms": "Net 45",
    "lines": [("GLF-B-14-2", "", "Bolt 1/4-20x2 zinc", 3, "BOX", 34.00)],
}


def clean_pdf(po: dict) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    _po_page(c, po)
    c.showPage()
    c.save()
    return buf.getvalue()


def _scan_of(pdf: bytes, rotate: int = 0) -> Image.Image:
    import pypdfium2 as pdfium

    page = pdfium.PdfDocument(pdf)[0]
    img = page.render(scale=110 / 72).to_pil().convert("L")
    return img.rotate(rotate, expand=True) if rotate else img


def fax_pdf(po: dict) -> bytes:
    cover = io.BytesIO()
    c = canvas.Canvas(cover, pagesize=letter)
    c.setFont("Helvetica-Bold", 28)
    c.drawString(60, 700, "FAX")
    c.setFont("Helvetica", 14)
    c.drawString(60, 660, "To: Order Desk   From: Purchasing   Pages: 2")
    c.drawString(60, 640, "Please confirm receipt of attached order.")
    c.showPage()
    c.save()
    pages = [_scan_of(cover.getvalue()), _scan_of(clean_pdf(po), rotate=180)]
    out = io.BytesIO()
    pages[0].save(out, format="PDF", save_all=True, append_images=pages[1:], resolution=110)
    return out.getvalue()


def fax_tiff(po: dict) -> bytes:
    pages = [_scan_of(clean_pdf(po)).convert("1")]
    out = io.BytesIO()
    pages[0].save(out, format="TIFF", save_all=True, append_images=pages[1:], compression="group4")
    return out.getvalue()


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "po_midwest_clean.pdf").write_bytes(clean_pdf(MIDWEST))
    (out / "po_greatlakes_fax.pdf").write_bytes(fax_pdf(GREAT_LAKES))
    summit = {**MIDWEST, "buyer_company": "Summit Hardware & Tool", "po_number": "S-55102",
              "bill_to": ["Summit Hardware", "88 Ridge Rd", "Denver CO 80205", ""],
              "ship_to": ["Summit Hardware", "88 Ridge Rd", "Denver CO 80205", ""],
              "lines": [("", "TP-DUCT-48", "Duct tape 48mm silver", 2, "CS", 159.00)]}
    (out / "po_summit_fax.tiff").write_bytes(fax_tiff(summit))
    print(f"wrote samples to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "samples"))
