"""Build the labeled evaluation sets for every document pack (eval/packs/<pack>/docs).

    python eval/make_packs.py

All companies and people are invented. Layouts vary on purpose: different fonts,
column orders, label wording, date formats, scans, batches and packets. Expected
answers live in eval/packs/<pack>/cases.yaml.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import reportlab.rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

sys.path.insert(0, str(Path(__file__).parent))
from make_po_set import _images_to_pdf, _scan  # noqa: E402

reportlab.rl_config.invariant = 1  # the same input always gives the same file

ROOT = Path(__file__).parent / "packs"


class Look:
    """One company's house style."""

    def __init__(self, font: str = "Helvetica", size: float = 9, accent: str = "#1f3a5f", grid: bool = True, page=letter):
        bold = {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold", "Courier": "Courier-Bold"}[font]
        self.font, self.bold, self.size, self.grid, self.page = font, bold, size, grid, page
        self.accent = colors.HexColor(accent)
        self.p = ParagraphStyle("p", fontName=font, fontSize=size, leading=size * 1.3)
        self.small = ParagraphStyle("s", parent=self.p, fontSize=size - 2, leading=(size - 2) * 1.3)
        self.h = ParagraphStyle("h", fontName=bold, fontSize=size + 9, leading=size + 13, textColor=self.accent)
        self.b = ParagraphStyle("b", parent=self.p, fontName=bold)

    def text(self, s: str, style: str = "p") -> Paragraph:
        return Paragraph(s.replace("\n", "<br/>"), getattr(self, style))

    def side(self, *cells: str, widths: list[float] | None = None, box: bool = False) -> Table:
        t = Table([[self.text(c) for c in cells]], colWidths=widths or [530 / len(cells)] * len(cells))
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4)]
        t.setStyle(TableStyle(style + ([("GRID", (0, 0), (-1, -1), 0.5, colors.grey)] if box else [])))
        return t

    def table(self, head: list[str], rows: list[list], widths: list[float]) -> Table:
        t = Table([[self.text(h, "b") for h in head]] + [[self.text(str(c)) for c in r] for r in rows], colWidths=widths, repeatRows=1)
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 1, self.accent)]
        t.setStyle(TableStyle(style + ([("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey)] if self.grid else [])))
        return t

    def pdf(self, *story) -> bytes:
        buf = io.BytesIO()
        flow = [Spacer(1, 10) if s == 0 else PageBreak() if s == "page" else s for s in story]
        SimpleDocTemplate(buf, pagesize=self.page, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36).build(flow)
        return buf.getvalue()


def join(*pdfs: bytes) -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for p in pdfs:
        for page in PdfReader(io.BytesIO(p)).pages:
            w.add_page(page)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def scan(pdf: bytes, rotate: float = 0) -> bytes:
    return _images_to_pdf(_scan(pdf, rotate=rotate, dpi=130), dpi=130)


def m(v: float) -> str:
    return f"{v:,.2f}"


# ------------------------------------------------------------------ vendor invoices

ALLIED = Look(accent="#7a1f1f")
COAT = Look("Times-Roman", 10, "#224422", grid=False)
NEWCO = Look("Courier", 8.5, "#000000")
US = "Example Manufacturing Co\n100 Factory Way\nPeoria, IL 61602"


def allied_invoice(no: str, date: str, due: str, po: str, rows: list, freight: float = 0, pages: int = 1) -> bytes:
    sub = sum(r[2] * r[3] for r in rows)
    lines = [[r[0], r[1], f"{r[2]:,}", m(r[3]), m(r[2] * r[3])] for r in rows]
    L = ALLIED
    head = [L.side("<b><font size=15>Allied Steel Distributors Inc</font></b>\n900 Foundry Rd, Gary, IN 46402",
                   f"<b>INVOICE {no}</b>\nInvoice date {date}\nDue {due}\nYour order {po}\nTerms Net 30"), 0,
            L.side(f"<b>Bill to</b>\n{US}", "<b>Remit to</b>\nAllied Steel Distributors Inc\n900 Foundry Rd\nGary, IN 46402"), 0]
    cols = ["Item", "Description", "Qty", "Unit price", "Amount"]
    w = [90, 220, 50, 80, 90]
    foot = [0, L.text(f"Subtotal {m(sub)}"), L.text(f"Freight {m(freight)}"), L.text("Sales tax 0.00"),
            L.text(f"<b>TOTAL DUE USD {m(sub + freight)}</b>")]
    if pages == 1:
        return L.pdf(*head, L.table(cols, lines, w), *foot)
    return L.pdf(*head, L.table(cols, lines[:1], w), 0, L.text("Continued on page 2"), "page",
                 L.text(f"Allied Steel Distributors Inc - Invoice {no} - page 2 of 2", "b"), 0, L.table(cols, lines[1:], w), *foot)


def coating_invoice(no: str, date: str, price: float, qty: int, freight: float, tax: float) -> bytes:
    L, sub = COAT, price * qty
    return L.pdf(L.text("PRECISION COATINGS LLC", "h"), L.text("12 Mill St, Akron OH 44308 | ar@precisioncoat.com"), 0,
                 L.side(f"Sold to:\n{US}", f"Invoice No. {no}\nDate: {date}\nCust. P.O.: 4500019\nTerms: 2% 10, Net 45"), 0,
                 L.table(["Qty", "Service", "Each", "Extension"], [[qty, "Powder coating service, per lot (SV-PWD-COAT)", f"${m(price)}", f"${m(sub)}"]], [50, 290, 90, 90]), 0,
                 L.text(f"Merchandise ${m(sub)}"), L.text(f"Shipping &amp; handling ${m(freight)}"), L.text(f"Sales tax ${m(tax)}"),
                 L.text(f"<b>Please pay this amount: ${m(sub + freight + tax)}</b>"), 0, L.text("Mail checks to 12 Mill St, Akron OH 44308", "small"))


def newco_invoice() -> bytes:
    L = NEWCO
    return L.pdf(L.text("TRIDENT JANITORIAL SUPPLY", "h"), L.text("88 Canal Row, Moline IL 61265"), 0,
                 L.text("INVOICE# TJ-3391      DATE 12/03/26      DUE 01/02/27"), L.text("BILL TO: EXAMPLE MANUFACTURING CO, PEORIA IL"), 0,
                 L.table(["SKU", "ITEM", "QTY", "PRICE", "EXT"], [["TR-LINER60", "CAN LINER 60 GAL CASE", 8, "31.75", "254.00"],
                                                                 ["TR-SOAP1G", "HAND SOAP 1 GALLON", 12, "9.40", "112.80"]], [80, 220, 50, 70, 80]), 0,
                 L.text("SUBTOTAL 366.80   TAX 22.93   BALANCE DUE 389.73"))


def statement() -> bytes:
    L = ALLIED
    return L.pdf(L.text("Statement of Account", "h"), L.text("Allied Steel Distributors Inc, 900 Foundry Rd, Gary, IN 46402"), 0,
                 L.text("Customer: Example Manufacturing Co    Statement date 11/30/2026"), 0,
                 L.table(["Date", "Reference", "Charges", "Payments", "Balance"],
                         [["11/11/2026", "INV 88231", "9,700.00", "", "9,700.00"], ["11/24/2026", "INV 88304", "6,187.50", "", "15,887.50"]], [90, 130, 90, 90, 90]), 0,
                 L.text("This is a statement, not an invoice. Balance 15,887.50"))


# ------------------------------------------------------------------ supplier confirmations

def kestrel_ack() -> bytes:
    L = Look(accent="#0b6e4f")
    rows = [["10", "KB6205RS", "BRG-6205-2RS", "Ball brg 6205-2RS", 400, "4.05", "1,620.00", "05-Feb-27"],
            ["20", "KB6308ZZ", "BRG-6308-ZZ", "Ball brg 6308-ZZ", 120, "11.40", "1,368.00", "05-Feb-27"],
            ["30", "KVB68", "BLT-B68", "V-belt B68", 60, "9.75", "585.00", "26-Feb-27"]]
    return L.pdf(L.text("Kestrel Bearings &amp; Drives", "h"), L.text("ORDER ACKNOWLEDGEMENT", "b"), 0,
                 L.side("Our order: KSO-90412\nAcknowledged: 14-Dec-26\nYour PO: P-70115", "Customer:\nExample Manufacturing Co\nPeoria IL", "Terms: Net 30\nFOB origin, freight collect"), 0,
                 L.table(["Ln", "Kestrel #", "Your part", "Description", "Qty", "Net each", "Ext", "Ships"], rows, [28, 65, 90, 110, 40, 55, 65, 65]), 0,
                 L.text("Order total USD 3,573.00", "b"), 0,
                 L.text("Please note: bearing steel surcharge applied to line 10. Line 30 is on allocation from the mill."))


def allied_ack() -> bytes:
    L = ALLIED
    return L.pdf(L.side("<b><font size=15>Allied Steel Distributors Inc</font></b>\n900 Foundry Rd, Gary, IN 46402", "<b>SALES ORDER CONFIRMATION</b>\nS.O. 551207\n12/10/2026"), 0,
                 L.text("Customer PO P-70122  |  Est. ship date 01/22/2027  |  Terms Net 30  |  Prepaid"), 0,
                 L.table(["Item", "Description", "Ordered", "U/M", "Price", "Extended"],
                         [["CR14-4896", "CR sheet 14ga 48 x 96", 200, "SHT", "48.50", "9,700.00"], ["CR16-4896", "CR sheet 16ga 48 x 96", 150, "SHT", "41.25", "6,187.50"]],
                         [80, 190, 60, 45, 70, 85]), 0, L.text("Total 15,887.50", "b"))


def orion_ack() -> bytes:
    L = Look("Times-Roman", 10, "#333366", grid=False)
    return L.pdf(L.text("ORION FLUID POWER CORP.", "h"), 0, L.text("Confirmation of your purchase order no. <b>P-70131</b>"), L.text("Dated December 11, 2026 / Orion ref. 26-11873"), 0,
                 L.text("We are pleased to confirm the following. Delivery week of February 15, 2027 (ship date February 15, 2027)."), 0,
                 L.table(["Quantity", "Part", "Unit price", "Amount"], [["10 EA", "OC-2008-TR hydraulic cylinder, 2 in bore, 8 in stroke", "186.00", "1,860.00"]], [70, 280, 80, 80]), 0,
                 L.text("Total $1,860.00"), 0, L.text("Hose OH-38-R2 is out of stock and has been removed from this order. Two cylinders short due to seal kit supply."))


def kestrel_quote() -> bytes:
    L = Look(accent="#0b6e4f")
    return L.pdf(L.text("Kestrel Bearings &amp; Drives", "h"), L.text("QUOTATION Q-22871 - valid 30 days", "b"), 0,
                 L.table(["Part", "Description", "Qty", "Price"], [["KB6206RS", "Ball brg 6206-2RS", 200, "4.60"]], [90, 200, 60, 80]), 0,
                 L.text("This is a quotation only. Please send a purchase order to proceed."))


# ------------------------------------------------------------------ import packets

def packet_home(bl_weight: str) -> list[bytes]:
    L = Look(page=A4, size=8.5, accent="#8b0000")
    lines = [["1", "HL-LMP-220", "Table lamp, steel base, LED", "9405.21", "China", "600 PCS", "12.40", "7,440.00"],
             ["2", "HL-MUG-330", "Porcelain mug 330ml, white", "6912.00", "China", "4,800 PCS", "0.85", "4,080.00"]]
    more = [["3", "HL-LMP-221", "Table lamp, wooden base, LED", "9405.21", "China", "300 PCS", "14.10", "4,230.00"]]
    w = [20, 65, 130, 50, 45, 65, 50, 70]
    cols = ["No", "Item", "Description of goods", "HS code", "Origin", "Quantity", "Unit USD", "Amount USD"]
    ci = L.pdf(L.text("NINGBO BRIGHTWAY HOUSEWARES CO., LTD.", "h"), L.text("No. 288 Jiangnan Road, Ningbo, Zhejiang 315040, China"), L.text("COMMERCIAL INVOICE", "b"), 0,
               L.side("Sold to:\nHarborline Home Goods, Inc.\n1400 Dock Street, Suite 5\nBaltimore, MD 21230 USA", "Invoice No.: BW-26-1187\nDate: 2026/11/20\nP/O: HL-PO-5521\nTerms: FOB NINGBO\nCurrency: USD"), 0,
               L.table(cols, lines, w), 0, L.text("To be continued"), "page",
               L.text("COMMERCIAL INVOICE BW-26-1187 (page 2/2)", "b"), 0, L.table(cols, more, w), 0,
               L.text("TOTAL: 5,700 PCS     USD 15,750.00", "b"), L.text("SAY US DOLLARS FIFTEEN THOUSAND SEVEN HUNDRED FIFTY ONLY"))
    pl = L.pdf(L.text("NINGBO BRIGHTWAY HOUSEWARES CO., LTD.", "h"), L.text("PACKING LIST", "b"), L.text("Invoice No.: BW-26-1187    Date: 2026/11/20"), 0,
               L.table(["Item", "Description", "Qty (PCS)", "CTNS", "N.W. (KGS)", "G.W. (KGS)", "CBM"],
                       [["HL-LMP-220", "Table lamp", "600", "100", "900.0", "1,050.0", "9.60"], ["HL-MUG-330", "Porcelain mug", "4,800", "200", "1,680.0", "1,900.0", "8.40"],
                        ["HL-LMP-221", "Table lamp", "300", "50", "480.0", "560.0", "4.80"]], [80, 100, 65, 50, 70, 70, 50]), 0,
               L.text("TOTAL: 5,700 PCS / 350 CARTONS / N.W. 3,060.0 KGS / G.W. 3,510.0 KGS / 22.80 CBM", "b"))
    B = Look(page=A4, size=8, accent="#003366")
    bl = B.pdf(B.text("MERIDIAN PACIFIC LINE", "h"), B.text("BILL OF LADING FOR OCEAN TRANSPORT", "b"), 0,
               B.side("SHIPPER\nNingbo Brightway Housewares Co., Ltd.", "B/L NO.\nMPLU2611NGB0457", box=True),
               B.side("CONSIGNEE\nHarborline Home Goods Inc, Baltimore MD", "NOTIFY PARTY\nExample Customs Brokerage", box=True),
               B.side("VESSEL / VOYAGE\nPACIFIC HERON / 048E", "PORT OF LOADING\nNINGBO, CHINA", "PORT OF DISCHARGE\nBALTIMORE, MD", box=True), 0,
               B.table(["Container / Seal", "Packages", "Description", "Gross weight", "Measurement"],
                       [["MPLU 482913-1 40HC\nSeal CN8841207", "350 CARTONS", "HOUSEWARES (LAMPS, PORCELAIN MUGS)\nFREIGHT COLLECT", f"{bl_weight} KGS", "22.800 CBM"]], [120, 80, 170, 80, 75]), 0,
               B.text("SHIPPED ON BOARD 26 NOV 2026"))
    return [ci, pl, bl]


def packet_outdoor() -> list[bytes]:
    L = Look("Times-Roman", 10, "#444400", page=A4)
    ci = L.pdf(L.text("Commercial Invoice", "h"), 0,
               L.side("Exporter\nSaigon Trail Gear JSC\n45 Vo Van Kiet, District 5\nHo Chi Minh City, Vietnam", "Importer\nCascade Outdoor Supply LLC\n77 Alder Ave\nPortland, OR 97205", "Invoice STG/2026/0931\nDate 02 Dec 2026\nCIF Portland OR\nAll goods made in Vietnam"), 0,
               L.table(["Style", "Goods", "HTS", "Qty", "Price", "Total"],
                       [["CO-TENT-4P", "Camping tent, 4 person, polyester", "6306.22.9030", "250 ea", "$38.00", "$9,500.00"],
                        ["CO-BAG-65L", "Trekking backpack 65 L, nylon", "4202.92.1500", "400 ea", "$21.50", "$8,600.00"]], [75, 170, 80, 55, 60, 80]), 0,
               L.text("Goods $18,100.00\nOcean freight $1,240.00\nInsurance $60.00\n<b>Total CIF USD 19,400.00</b>"))
    pl = L.pdf(L.text("Packing List", "h"), L.text("Saigon Trail Gear JSC - ref. invoice STG/2026/0931"), 0,
               L.table(["Style", "Qty", "Cartons", "Net kg", "Gross kg"], [["CO-TENT-4P", 250, 125, "1,125", "1,250"], ["CO-BAG-65L", 400, 80, "640", "740"]], [120, 60, 70, 80, 80]), 0,
               L.text("Totals: 650 pcs, 205 cartons, net 1,765 kg, gross 1,990 kg"))
    return [ci, pl]


# ------------------------------------------------------------------ certificates of insurance

def coi(insured: str, date: str, rows: list[list[str]], ops: str, insurers: str) -> bytes:
    L = Look(size=8, accent="#000000")
    return L.pdf(L.side("<b><font size=13>CERTIFICATE OF LIABILITY INSURANCE</font></b>", f"DATE (MM/DD/YYYY)\n{date}", widths=[400, 130], box=True),
                 L.text("THIS CERTIFICATE IS ISSUED AS A MATTER OF INFORMATION ONLY AND CONFERS NO RIGHTS UPON THE CERTIFICATE HOLDER.", "small"),
                 L.side("PRODUCER\nHarbor Point Insurance Agency\n210 Commerce St, Richmond VA 23219\ncerts@harborpointins.com", f"INSURER(S) AFFORDING COVERAGE\n{insurers}", box=True),
                 L.side(f"INSURED\n{insured}", "CERTIFICATE NUMBER: 26-27 Master", box=True), 0,
                 L.table(["INSR LTR", "TYPE OF INSURANCE", "ADDL INSD", "SUBR WVD", "POLICY NUMBER", "POLICY EFF", "POLICY EXP", "LIMITS"], rows, [32, 110, 34, 34, 80, 56, 56, 132]), 0,
                 L.side(f"DESCRIPTION OF OPERATIONS / LOCATIONS / VEHICLES\n{ops}", box=True),
                 L.side("CERTIFICATE HOLDER\nExample Construction Group\n500 Builder Way\nCharlotte, NC 28202", "AUTHORIZED REPRESENTATIVE\nM. Delacroix", box=True))


GL = "COMMERCIAL GENERAL LIABILITY\n[ ] CLAIMS-MADE [X] OCCUR"
AUTO = "AUTOMOBILE LIABILITY\n[X] ANY AUTO"
UMB = "[X] UMBRELLA LIAB [X] OCCUR"
WC = "WORKERS COMPENSATION AND EMPLOYERS' LIABILITY"


def cois() -> dict[str, bytes]:
    two = "INSURER A: Granite Mutual Insurance Co\nINSURER B: Tidewater Casualty Co"
    good = coi("Ridgeway Electrical Contractors, LLC\n18 Substation Rd, Gastonia, NC 28054", "12/08/2026", [
        ["A", GL, "X", "X", "GMC-7741920", "07/01/2026", "07/01/2027", "EACH OCCURRENCE $ 1,000,000\nMED EXP $ 10,000\nGENERAL AGGREGATE $ 2,000,000"],
        ["A", AUTO, "", "", "GMA-5520187", "07/01/2026", "07/01/2027", "COMBINED SINGLE LIMIT $ 1,000,000"],
        ["B", WC, "N/A", "X", "TWC-901144", "07/01/2026", "07/01/2027", "[X] PER STATUTE\nE.L. EACH ACCIDENT $ 1,000,000"]],
        "Project: Elm Street Medical Office. Certificate holder is additional insured on GL as required by written contract.", two)
    roof = coi("Tri County Roofing & Sheet Metal, Inc.\n9 Shingle Ct, Concord, NC 28025", "12/09/2026", [
        ["A", GL, "X", "X", "GMC-6610045", "03/15/2026", "03/15/2027", "EACH OCCURRENCE $ 1,000,000\nGENERAL AGGREGATE $ 2,000,000"],
        ["A", AUTO, "X", "", "GMA-6610046", "03/15/2026", "03/15/2027", "COMBINED SINGLE LIMIT $ 1,000,000"],
        ["A", UMB, "X", "", "GMU-6610047", "03/15/2026", "03/15/2027", "EACH OCCURRENCE $ 2,000,000\nAGGREGATE $ 2,000,000"],
        ["B", WC, "N/A", "", "TWC-774310", "03/15/2026", "03/15/2027", "[X] PER STATUTE\nE.L. EACH ACCIDENT $ 1,000,000"]],
        "Roof replacement, Building C.", two)
    window = coi("Clearview Window Cleaning Co\n77 Glass Ln, Charlotte NC 28205", "12/01/2026", [
        ["A", GL, "X", "", "GMC-3300871", "11/01/2025", "11/01/2026", "EACH OCCURRENCE $ 1,000,000\nGENERAL AGGREGATE $ 2,000,000"]],
        "Quarterly window cleaning.", "INSURER A: Granite Mutual Insurance Co")
    return {"ridgeway_ok.pdf": good, "tricounty_scan.pdf": scan(roof, rotate=1.4), "clearview_expired.pdf": window}


# ------------------------------------------------------------------ freight bills

def freight_ok() -> bytes:
    L = Look(accent="#1d4e89")
    return L.pdf(L.side("<b><font size=14>BLUE RIDGE MOTOR FREIGHT, INC.</font></b>\nPO Box 1180, Roanoke VA 24006", "<b>FREIGHT BILL</b>\nPRO 338-104477\nDate 12/09/2026\nDue 01/08/2027"), 0,
                 L.side("SHIPPER\nExample Manufacturing Co\n100 Factory Way\nPeoria IL 61602", "CONSIGNEE\nGreat Lakes Fabrication LLC\n1550 Commerce Pkwy\nToledo OH 43612", "B/L BOL-448120\nPickup 12/07/2026"), 0,
                 L.table(["Pcs", "Description", "Class", "Weight", "Rate", "Charge"],
                         [["3 PLT", "Hardware, steel, NOI", "60", "2,150", "33.88 cwt", "728.42"], ["", "Discount 32%", "", "", "", "-233.09"], ["", "Fuel surcharge", "", "", "", "82.07"], ["", "Liftgate delivery", "", "", "", "35.00"]],
                         [50, 190, 50, 60, 80, 80]), 0, L.text("TOTAL CHARGES   $612.40", "b"))


def freight_over() -> bytes:
    L = Look("Courier", 9, "#000000", grid=False)
    bill = L.pdf(L.text("PLAINSWAY LTL", "h"), L.text("INVOICE  7719-0025831        INVOICE DATE 12-11-26"), L.text("PRO NUMBER 7719-0025831     CUSTOMER BOL BOL-448133"), 0,
                 L.text("FROM EXAMPLE MANUFACTURING, PEORIA IL"), L.text("TO   SUMMIT HARDWARE, 88 RIDGE RD, DENVER CO 80205"), 0,
                 L.table(["CHARGE", "WT/QTY", "AMOUNT"], [["LINEHAUL CL 70", "1,240 LB", "262.10"], ["FUEL 21.5%", "", "56.35"], ["REWEIGH/INSPECTION", "1", "28.00"], ["DETENTION 1 HR", "1", "75.00"]], [220, 100, 100]), 0,
                 L.text("PAY THIS AMOUNT   USD 421.45", "b"))
    pod = L.pdf(L.text("DELIVERY RECEIPT", "h"), 0, L.text("PRO 7719-0025831   DELIVERED 12-10-26 14:20"), L.text("RECEIVED BY: J. PARK   PIECES: 2   CONDITION: OK"), 0, L.text("THIS IS NOT A BILL"))
    return join(bill, pod)


# ------------------------------------------------------------------ more purchase orders

def summit_xlsx() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Order"
    for r in [["Summit Hardware & Tool Co.", None, None, None, None], ["88 Ridge Rd, Denver CO 80205"], [], ["PO Number", "S-55231"], ["PO Date", "2026-12-14"],
              ["Ship to", "88 Ridge Rd, Denver CO 80205"], ["Needed by", "2027-01-15"], ["Ship via", "UPS Ground, prepaid"], [],
              ["Item", "Description", "Qty", "UM", "Price"], ["HX-1420-ZP", "Hex bolt 1/4-20 x 2 zinc", 12, "BX", 38.0], ["TP-DUCT-48", "Duct tape 48mm silver", 36, "RL", 7.25]]:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def two_pos() -> bytes:
    def po(no: str, ship: str, rows: list) -> bytes:
        L = Look("Times-Roman", 10, "#5b3a00")
        return L.pdf(L.text("GREAT LAKES FABRICATION LLC", "h"), L.text("1550 Commerce Pkwy, Toledo, OH 43612"), 0, L.text(f"Purchase Order {no}     Date 12/15/2026", "b"),
                     L.text(f"Ship to: {ship}"), L.text("Required ship date: 01/20/2027     Freight prepaid &amp; add"), 0,
                     L.table(["Line", "Item", "Description", "Qty", "UM", "Unit"], rows, [35, 100, 200, 50, 40, 60]))
    return join(po("GL-21190", "Great Lakes Fabrication, 1550 Commerce Pkwy, Toledo OH 43612", [["1", "GLF-B-14-2", "Hex bolt 1/4-20x2 ZP", "4", "BX", "34.00"]]),
                po("GL-21191", "Great Lakes Fab Plant 2, 3300 Airport Hwy, Toledo OH 43614", [["1", "NT-1420-SS", "Hex nut 1/4-20 SS", "10", "BX", "16.50"], ["2", "HX-3816-ZP", "Hex bolt 3/8-16x3 ZP", "800", "EA", "0.88"]]))


def build() -> dict[str, dict[str, bytes]]:
    a = allied_invoice("88304", "11/24/2026", "12/24/2026", "4500012", [("RM-STL-16GA", "Cold rolled steel sheet 16ga", 150, 41.25)])
    b2 = allied_invoice("88391", "12/01/2026", "12/31/2026", "4500012", [("RM-STL-14GA", "Cold rolled steel sheet 14ga", 60, 48.50), ("RM-STL-16GA", "Cold rolled steel sheet 16ga", 40, 41.25)], freight=185, pages=2)
    c = coating_invoice("PC-7718", "Dec 2, 2026", 395.0, 4, 60.0, 0.0)
    home, home_bad = packet_home("3,510.0"), packet_home("3,810.0")
    outdoor = packet_outdoor()
    return {
        "invoice": {"allied_88304.pdf": a, "coatings_scan.pdf": scan(c, rotate=-1.6), "statement.pdf": statement(),
                    "batch_scan.pdf": scan(join(b2, coating_invoice("PC-7731", "Dec 9, 2026", 375.0, 2, 0.0, 0.0), newco_invoice()))},
        "order_acknowledgement": {"kestrel_changes.pdf": kestrel_ack(), "allied_clean.pdf": allied_ack(), "orion_short_scan.pdf": scan(orion_ack(), rotate=1.1), "kestrel_quote.pdf": kestrel_quote()},
        "import_entry": {"harborline_packet.pdf": join(*home_bad), "harborline_invoice.pdf": home[0], "harborline_packing.pdf": home[1], "harborline_bl.pdf": home[2],
                         "cascade_packet_scan.pdf": scan(join(*outdoor))},
        "insurance_certificate": cois(),
        "freight_invoice": {"blueridge_ok.pdf": freight_ok(), "plainsway_over_scan.pdf": scan(freight_over(), rotate=-0.8)},
        "purchase_order": {"summit_order.xlsx": summit_xlsx(), "greatlakes_two_pos.pdf": two_pos()},
    }


if __name__ == "__main__":
    for pack, files in build().items():
        d = ROOT / pack / "docs"
        d.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (d / name).write_bytes(data)
    print("wrote", sum(1 for _ in ROOT.glob("*/docs/*")), "documents")
