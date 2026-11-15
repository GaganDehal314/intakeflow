"""Build the labeled purchase-order evaluation set (eval/docs/).

    python eval/make_po_set.py

Eight documents chosen to cover the hard cases from real order desks. The
expected answers live in eval/cases.yaml.

  A po_midwest_clean.pdf     system PDF; customer part xref, legacy number, UOM aliases,
                             contract-price mismatch, unknown item
  B po_greatlakes_fax.pdf    fax: cover sheet + upside-down scan, "ASAP" date
  C po_summit_fax.tiff       single-page fax TIFF (G4), case UOM
  D po_bayou_multipage.pdf   different layout, 9 lines over 2 pages + T&C page,
                             written-out dates, collect freight with FedEx account, list-price mismatch
  E po_summit_handwritten.pdf  hand-filled printed order form, skewed scan, legacy numbers
  F po_greatlakes_nopo.pdf   "please ship" list; PO number and date only in the email body
  G invoice_not_a_po.pdf     a supplier invoice in the order inbox (must be ignored)
  H po_pnw_rotated.pdf       new customer not in the ERP, page scanned sideways (90°)
"""

from __future__ import annotations

import io
import random
from pathlib import Path

from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from intakeflow import samples

OUT = Path(__file__).parent / "docs"
W, H = letter
HAND_FONT = "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf"


def _pdf(draw_pages) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for draw in draw_pages:
        draw(c)
        c.showPage()
    c.save()
    return buf.getvalue()


def _scan(pdf: bytes, rotate: float = 0, dpi: int = 120, noise: bool = True) -> list[Image.Image]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    rng = random.Random(7)
    pages = []
    for i in range(len(doc)):
        img = doc[i].render(scale=dpi / 72).to_pil().convert("L")
        if rotate:
            img = img.rotate(rotate, expand=True, fillcolor=255)
        if noise:
            img = img.filter(ImageFilter.GaussianBlur(0.6))
            px = img.load()
            for _ in range(img.width * img.height // 400):
                px[rng.randrange(img.width), rng.randrange(img.height)] = rng.choice((0, 90, 200))
        pages.append(img)
    return pages


def _images_to_pdf(pages: list[Image.Image], dpi: int = 120) -> bytes:
    out = io.BytesIO()
    pages[0].save(out, format="PDF", save_all=True, append_images=pages[1:], resolution=dpi)
    return out.getvalue()


# ---------------------------------------------------------------- D: Bayou multipage

BAYOU_LINES = [
    ("HX-1420-ZP", "012345678905", "HEX BOLT 1/4-20X2 ZP", 1000, "EA", 0.42),
    ("HX-3816-ZP", "012345678912", "HEX BOLT 3/8-16X3 ZP", 500, "EA", 0.88),
    ("NT-1420-SS", "012345678929", "HEX NUT 1/4-20 SS 18-8", 20, "BX", 16.50),
    ("WS-0250-FL", "012345678936", "FLAT WASHER 1/4 ZINC", 2000, "EA", 0.05),
    ("GL-NIT-L", "012345678943", "NITRILE GLOVE LG 10BX/CS", 5, "CS", 119.00),
    ("TP-DUCT-48", "012345678950", "DUCT TAPE 48MM SILVER", 24, "RL", 7.25),
    ("TP-DUCT-48", "012345678950", "DUCT TAPE 48MM SILVER 24/CS", 2, "CS", 159.00),
    ("HX-1420-ZP", "012345678905", "HEX BOLT 1/4-20X2 ZP 100/BX", 10, "BX", 38.00),
    ("GL-NIT-L", "012345678943", "NITRILE GLOVE LG 100/BX", 12, "BX", 13.95),
]


def bayou() -> bytes:
    def header(c, page):
        c.setFillGray(0.15)
        c.rect(0, H - 70, W, 70, fill=1, stroke=0)
        c.setFillGray(1)
        c.setFont("Times-Bold", 22)
        c.drawString(36, H - 45, "BAYOU PACKAGING CORPORATION")
        c.setFont("Times-Roman", 10)
        c.drawString(36, H - 60, "700 Industrial Blvd · Baton Rouge, Louisiana 70805 · purchasing@bayoupack.com")
        c.setFillGray(0)
        c.setFont("Times-Bold", 12)
        c.drawRightString(W - 36, H - 95, f"Purchase Order  BPC-PO-118274   Page {page} of 3")

    def p1(c):
        header(c, 1)
        c.setFont("Times-Roman", 10)
        y = H - 125
        rows = [
            ("Order Date:", "November 12, 2026"), ("Deliver By:", "Dec. 3rd, 2026"),
            ("Supplier:", "Example Manufacturing Co, 100 Factory Way, Peoria IL 61602"),
            ("Ship To:", "Bayou Packaging Corp. Receiving, 700 Industrial Boulevard, Baton Rouge LA 70805"),
            ("Invoice To:", "Accounts Payable, same address"),
            ("Freight:", "COLLECT via FedEx Freight Economy - bill FedEx acct 7731-0042-9"),
            ("Terms:", "2% 10 Net 30"), ("Buyer:", "Renee Thibodeaux  (225) 555-0199"),
        ]
        for k, v in rows:
            c.setFont("Times-Bold", 10)
            c.drawString(36, y, k)
            c.setFont("Times-Roman", 10)
            c.drawString(120, y, v)
            y -= 15
        y -= 10
        cols = [36, 66, 150, 250, 430, 470, 510, 560]
        c.setFont("Times-Bold", 9)
        for x, t in zip(cols, ["#", "Item #", "UPC", "Description", "Qty", "U/M", "Unit $", "Amount"]):
            c.drawString(x, y, t)
        c.line(36, y - 4, W - 36, y - 4)
        c.setFont("Times-Roman", 9)
        for i, (item, upc, desc, q, u, p) in enumerate(BAYOU_LINES[:6], 1):
            y -= 18
            for x, t in zip(cols, [str(i), item, upc, desc, f"{q:,}", u, f"{p:.2f}", f"{q * p:,.2f}"]):
                c.drawString(x, y, t)
        c.drawString(36, 60, "Continued on next page")

    def p2(c):
        header(c, 2)
        y = H - 130
        cols = [36, 66, 150, 250, 430, 470, 510, 560]
        c.setFont("Times-Roman", 9)
        for i, (item, upc, desc, q, u, p) in enumerate(BAYOU_LINES[6:], 7):
            for x, t in zip(cols, [str(i), item, upc, desc, f"{q:,}", u, f"{p:.2f}", f"{q * p:,.2f}"]):
                c.drawString(x, y, t)
            y -= 18
        total = sum(q * p for *_, q, u, p in BAYOU_LINES)
        c.setFont("Times-Bold", 10)
        c.drawRightString(W - 36, y - 20, f"Merchandise Total:  ${total:,.2f}")
        c.setFont("Times-Roman", 9)
        c.drawString(36, y - 60, "Notes: Appointment required for delivery - call receiving 24h ahead. No partial shipments on line 5.")

    def p3(c):
        header(c, 3)
        c.setFont("Times-Bold", 11)
        c.drawString(36, H - 130, "STANDARD TERMS AND CONDITIONS OF PURCHASE")
        c.setFont("Times-Roman", 7)
        y = H - 150
        txt = ("1. Acceptance. This purchase order is an offer by Buyer and acceptance is expressly limited to its terms. "
               "2. Delivery. Time is of the essence. 3. Warranty. Seller warrants goods are free of defects. "
               "4. Price. Prices may not be increased without Buyer's written consent. 5. Invoices must reference the PO number. ") * 6
        for i in range(0, len(txt), 150):
            c.drawString(36, y, txt[i:i + 150])
            y -= 10

    return _pdf([p1, p2, p3])


# ---------------------------------------------------------------- E: handwritten form

def handwritten() -> bytes:
    pdfmetrics.registerFont(TTFont("Hand", HAND_FONT))

    def form(c):
        c.setFont("Helvetica-Bold", 18)
        c.drawString(40, H - 60, "SUMMIT HARDWARE & TOOL CO.")
        c.setFont("Helvetica", 9)
        c.drawString(40, H - 74, "88 Ridge Rd, Denver CO 80205  ·  Phone (303) 555-0170")
        c.setFont("Helvetica-Bold", 14)
        c.drawRightString(W - 40, H - 60, "ORDER FORM")
        labels = [("PO #", H - 110), ("Date", H - 135), ("Ship To", H - 160), ("Ship Via", H - 210), ("Need By", H - 235)]
        c.setFont("Helvetica", 10)
        for t, y in labels:
            c.drawString(40, y, t + ":")
            c.line(110, y - 3, 400, y - 3)
        c.line(110, H - 188, 400, H - 188)
        y0 = H - 280
        heads = [("Part No.", 40), ("Description", 150), ("Qty", 360), ("Unit", 410), ("Price", 460)]
        c.setFont("Helvetica-Bold", 10)
        for t, x in heads:
            c.drawString(x, y0, t)
        for i in range(8):
            c.line(40, y0 - 22 - i * 24, W - 40, y0 - 22 - i * 24)
        # handwriting
        c.setFont("Hand", 14)
        c.drawString(118, H - 107, "S-55180")
        c.drawString(118, H - 132, "11/13/26")
        c.drawString(118, H - 157, "Summit Hardware - 88 Ridge Rd")
        c.drawString(118, H - 185, "Denver, CO 80205")
        c.drawString(118, H - 207, "Will call / customer pickup")
        c.drawString(118, H - 232, "12/10")
        rows = [("42-3816", "3/8 hex bolts 3\"", "300", "ea", ".88"), ("51-1420", "1/4 SS nuts", "5", "box", "16.50")]
        for i, r in enumerate(rows):
            y = y0 - 18 - i * 24
            for (t, x) in zip(r, [40, 150, 360, 410, 460]):
                c.drawString(x + 2, y, t)
        c.setFont("Hand", 12)
        c.drawString(60, y0 - 240, "Thanks!  - Jake")

    return _images_to_pdf(_scan(_pdf([form]), rotate=-2.2))


# ---------------------------------------------------------------- F: PO number only in email

def no_po_number() -> bytes:
    def page(c):
        c.setFont("Helvetica-Bold", 14)
        c.drawString(50, H - 60, "GLF Purchasing")
        c.setFont("Helvetica", 10)
        c.drawString(50, H - 80, "Please ship the following to our main plant:")
        c.drawString(50, H - 95, "1550 Commerce Pkwy, Toledo, OH 43612")
        c.setFont("Helvetica-Bold", 10)
        y = H - 130
        for x, t in zip([50, 170, 360, 420, 470], ["Our P/N", "Description", "Qty", "UM", "Each"]):
            c.drawString(x, y, t)
        c.setFont("Helvetica", 10)
        y -= 18
        for x, t in zip([50, 170, 360, 420, 470], ["GLF-W-14", "1/4 flat washer zinc", "5,000", "EA", "0.05"]):
            c.drawString(x, y, t)
        c.drawString(50, y - 40, "Thank you, Marta K.")

    return _pdf([page])


# ---------------------------------------------------------------- G: invoice (not a PO)

def invoice() -> bytes:
    def page(c):
        c.setFont("Helvetica-Bold", 20)
        c.drawString(50, H - 60, "INVOICE")
        c.setFont("Helvetica", 10)
        c.drawString(50, H - 80, "Allied Steel Distributors Inc · 900 Foundry Rd · Gary, IN 46402")
        c.drawRightString(W - 50, H - 60, "Invoice # 88231")
        c.drawRightString(W - 50, H - 75, "Invoice Date: 11/11/2026")
        c.drawRightString(W - 50, H - 90, "Your PO: 4500012   Terms: Net 30")
        c.drawString(50, H - 130, "Bill To: Example Manufacturing Co, 100 Factory Way, Peoria IL 61602")
        c.drawString(50, H - 170, "1  RM-STL-14GA  Cold rolled steel sheet 14ga   200 @ 48.50   9,700.00")
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(W - 50, H - 220, "Amount Due: $9,700.00")
        c.setFont("Helvetica", 9)
        c.drawString(50, H - 250, "Remit to: Allied Steel Distributors, PO Box 4410, Chicago IL 60680")

    return _pdf([page])


# ---------------------------------------------------------------- H: unknown customer, sideways

PNW = {
    **samples.MIDWEST,
    "buyer_company": "Pacific Northwest Lumber & Supply",
    "buyer_address": "4410 Marine View Dr, Tacoma, WA 98422",
    "po_number": "PNW-30017",
    "date": "11/12/2026",
    "bill_to": ["Pacific Northwest Lumber", "4410 Marine View Dr", "Tacoma, WA 98422", ""],
    "ship_to": ["PNW Lumber Yard 3", "1802 Port of Tacoma Rd", "Tacoma, WA 98421", ""],
    "ship_via": "Best Way",
    "freight": "Prepaid & Add",
    "required": "12/15/2026",
    "buyer": "Sam Okafor",
    "lines": [("PN-4471", "HX-3816-ZP", "3/8-16 x 3 hex bolt zinc", 250, "EA", 0.88),
              ("PN-5520", "TP-DUCT-48", "Duct tape 48mm", 48, "RL", 7.25)],
    "notes": "New account - please send credit application.",
}


def pnw_rotated() -> bytes:
    return _images_to_pdf(_scan(samples.clean_pdf(PNW), rotate=90))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    samples.main(OUT)  # A, B, C
    (OUT / "po_bayou_multipage.pdf").write_bytes(bayou())
    (OUT / "po_summit_handwritten.pdf").write_bytes(handwritten())
    (OUT / "po_greatlakes_nopo.pdf").write_bytes(no_po_number())
    (OUT / "invoice_not_a_po.pdf").write_bytes(invoice())
    (OUT / "po_pnw_rotated.pdf").write_bytes(pnw_rotated())
    print(f"wrote {len(list(OUT.iterdir()))} documents to {OUT}")


if __name__ == "__main__":
    main()
