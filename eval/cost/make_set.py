"""Build the documents of the cost benchmark: nine forms, eight documents each (eval/cost/docs, truth.json).

    python eval/cost/make_set.py

The first three documents of each form are the ones a template is learned from; the other five are the test.
The last document of most text forms breaks the pattern on purpose (a new charge, a correction, a different block),
because a reader that only works on identical forms would send wrong values without anyone noticing.
All companies are invented. Three forms exist only as scans.
"""

from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
SEED = 2000  # the rules reader was developed on seed 1000; these documents were made afterwards
sys.path.insert(0, str(ROOT.parent))
from make_packs import Look, m, scan  # noqa: E402

US = "Example Manufacturing Co\n100 Factory Way\nPeoria, IL 61602"
GOODS = [("RM-STL-14GA", "Cold rolled steel sheet 14ga 48 x 96"), ("RM-STL-16GA", "Cold rolled steel sheet 16ga 48 x 96, mill finish, lightly oiled, slip-sheeted"),
         ("RM-ALU-063", "Aluminum sheet .063 5052-H32"), ("FT-ELB-90", "Pipe elbow 90 deg, 1/2 in, galvanized"), ("BRG-6205", "Ball bearing 6205-2RS"),
         ("GL-NIT-L", "Nitrile gloves, large, 100 per box"), ("TP-DUCT-48", "Duct tape 48 mm x 55 m, silver"), ("SW-LIM-02", "Limit switch, roller lever, IP67, with 2 m cable and mounting plate"),
         ("CB-14-3C", "Cable 14 AWG 3 conductor, per foot"), ("PMP-SEAL-K", "Pump seal kit"), ("FLT-HYD-10", "Hydraulic filter 10 micron"), ("LUB-GRS-14", "Grease cartridge 14 oz, lithium complex")]
PLACES = [("Great Lakes Fabrication LLC", "1550 Commerce Pkwy", "Toledo", "OH", "43612"), ("Summit Hardware & Tool", "88 Ridge Rd", "Denver", "CO", "80205"),
          ("Bayou Packaging Corp", "700 Industrial Blvd", "Baton Rouge", "LA", "70805"), ("Mill City Hardware", "2935 Garfield Ave", "Minneapolis", "MN", "55408"),
          ("Cascade Outdoor Supply", "77 Alder Ave", "Portland", "OR", "97205"), ("Lone Star Pumps", "4410 Pearl St", "Austin", "TX", "78756")]


class Maker:
    def __init__(self, name: str, seed: int):
        self.r = random.Random(seed)
        self.name = name

    def day(self, start: date = date(2026, 9, 1), span: int = 100) -> date:
        return start + timedelta(days=self.r.randrange(span))

    def goods(self, n: int, qty: int = 400, price: int = 9000) -> list[tuple[str, str, int, float]]:
        return [(*self.r.choice(GOODS), self.r.randint(1, qty), self.r.randint(150, price) / 100) for _ in range(n)]


def us(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def eu(v: float) -> str:
    return m(v).replace(",", "~").replace(".", ",").replace("~", ".")


def total(rows: list) -> float:
    return round(sum(round(r[2] * r[3], 2) for r in rows), 2)


def bill(no: str, d: date, due: date | None, vendor: str, po: str, rows: list, tax: float, freight: float, sub: float, due_total: float, **more) -> dict:
    lines = [{"vendor_item_number": r[0], "description": r[1], "quantity": r[2], "unit_price": r[3], "amount": round(r[2] * r[3], 2)} for r in rows]
    return {"header": {"invoice_number": no, "invoice_date": d.isoformat(), "due_date": due.isoformat() if due else None, "vendor_name": vendor, "po_number": po,
                       "tax_amount": tax, "freight_amount": freight, "subtotal": sub, "total_due": due_total, **more}, "lines": lines}


# ------------------------------------------------------------------ supplier invoices

def delta(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look(accent="#8a4b08")
    d = k.day()
    rows, no, po = k.goods(k.r.randint(1, 7)), f"D{k.r.randint(210000, 219999)}", f"45{k.r.randint(10000, 99999)}"
    sub, freight = total(rows), k.r.choice([0.0, 85.0, 142.5])
    tax = round(sub * 0.0625, 2)
    extra = 45.0 if i == 7 else 0.0  # a charge this supplier never billed before
    grand = round(sub + tax + freight + extra, 2)
    table = [[r[0], r[1], f"{r[2]:,}", m(r[3]), m(r[2] * r[3])] for r in rows]
    pdf = L.pdf(L.side("<b><font size=15>Delta Industrial Supply</font></b>\n4100 Harbor Fwy, Long Beach, CA 90810", f"<b>INVOICE</b>\nNumber: {no}\nDate: {us(d)}\nDue: {us(d + timedelta(30))}"), 0,
                L.side(f"<b>Sold to</b>\n{US}", f"Customer PO: {po}\nTerms: Net 30\nShip via: {k.r.choice(['UPS Ground', 'Our truck', 'Saia LTL'])}"), 0,
                L.table(["Part no.", "Description", "Qty", "Price", "Extended"], table, [90, 215, 50, 80, 95]), 0,
                L.text(f"Merchandise total {m(sub)}"), L.text(f"Sales tax 6.25% {m(tax)}"), L.text(f"Freight {m(freight)}"),
                *([L.text(f"Energy surcharge {m(extra)}")] if extra else []), L.text(f"<b>Amount due {m(grand)}</b>"))
    return pdf, bill(no, d, d + timedelta(30), "Delta Industrial Supply", po, rows, tax, freight, sub, grand)


def rhein(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look("Times-Roman", 10, "#003355", grid=False)
    d = k.day()
    rows, no, po = k.goods(k.r.randint(2, 6), 90, 48000), f"RE-2026-{k.r.randint(3000, 9999)}", f"PO-{k.r.randint(70000, 79999)}"
    sub = total(rows)
    freight = float(k.r.choice([120, 245, 310]))
    grand = round(sub + freight, 2)
    f = lambda x: x.strftime("%d.%m.%Y")  # noqa: E731
    table = [[str(n), r[0], r[1], str(r[2]), eu(r[3]), eu(r[2] * r[3])] for n, r in enumerate(rows, 1)]
    note = [0, L.text("Attention: our bank details have changed. Please contact your account manager before paying.", "b")] if i == 7 else []
    pdf = L.pdf(L.text("Rheinwerk Antriebstechnik GmbH", "h"), L.text("Industriestr. 44, 50735 Köln, Germany | VAT DE811234567", "small"), 0,
                L.side(US + "\nUSA", f"Invoice no.: {no}\nInvoice date: {f(d)}\nYour order: {po}\nPayable by: {f(d + timedelta(45))}"), 0,
                L.table(["Pos", "Article", "Description", "Qty", "Unit EUR", "Total EUR"], table, [30, 85, 210, 40, 75, 85]), 0,
                L.text(f"Net goods value EUR {eu(sub)}"), L.text(f"Freight and packing EUR {eu(freight)}"), L.text(f"<b>Invoice total EUR {eu(grand)}</b>"),
                L.text("Tax-free export delivery."), *note)
    return pdf, bill(no, d, d + timedelta(45), "Rheinwerk Antriebstechnik GmbH", po, rows, None, freight, sub, grand)


def orchard(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look("Courier", 9, "#000000", grid=False)
    d = k.day()
    rows, no, po = k.goods(k.r.randint(1, 5), 60, 6000), f"{k.r.randint(400000, 499999)}", f"45{k.r.randint(10000, 99999)}"
    sub = total(rows)
    tax = round(sub * 0.07, 2)
    grand = round(sub + tax, 2)
    table = [[str(r[2]), r[0], r[1].upper(), m(r[3]), m(r[2] * r[3])] for r in rows]
    pdf = L.pdf(L.text("ORCHARD PARK ELECTRIC &amp; SUPPLY", "h"), L.text("2210 SOUTH ST  LAFAYETTE IN 47904  (765) 555-0148"), 0,
                L.side(f"INVOICE {no}", f"DATE {d.strftime('%m/%d/%y')}", f"YOUR P.O. {po}"), 0, L.text("SOLD TO: EXAMPLE MANUFACTURING CO, 100 FACTORY WAY, PEORIA IL 61602"), 0,
                L.table(["QTY", "ITEM", "DESCRIPTION", "PRICE", "AMOUNT"], table, [40, 95, 235, 75, 85]), 0,
                L.side("TERMS NET 10TH", f"SUBTOTAL {m(sub)}\nTAX {m(tax)}\nPAY THIS AMOUNT {m(grand)}"))
    rows = [(a, b.upper(), c, e) for a, b, c, e in rows]
    return scan(pdf, rotate=k.r.uniform(-1.2, 1.2)), bill(no, d, None, "ORCHARD PARK ELECTRIC & SUPPLY", po, rows, tax, None, sub, grand)


def metro(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look(size=8, accent="#444444")
    d = k.day()
    rows = k.goods(k.r.randint(14, 32), 120, 5000)
    no, po = f"MF-{k.r.randint(10000, 99999)}", f"P{k.r.randint(600000, 699999)}"
    sub = total(rows)
    freight, tax = 0.0, round(sub * 0.08, 2)
    grand = round(sub + tax, 2)
    table = [[r[0], r[1], "EA", str(r[2]), m(r[3]), m(r[2] * r[3])] for r in rows]
    pdf = L.pdf(L.text("METRO FASTENER &amp; MRO", "h"), L.side("INVOICE NO.\n" + no, "INVOICE DATE\n" + d.strftime("%b %d, %Y"), "CUSTOMER P.O.\n" + po, "DUE DATE\n" + (d + timedelta(30)).strftime("%b %d, %Y"), box=True), 0,
                L.side(f"BILL TO\n{US}", f"REMIT TO\nMetro Fastener &amp; MRO\nPO Box {'8801' if i < 7 else '9954'}\nChicago, IL 60680"), 0,
                L.table(["Item", "Description", "UM", "Shipped", "Unit price", "Amount"], table, [90, 210, 30, 50, 70, 80]), 0,
                L.side("", f"SUBTOTAL\n{m(sub)}", f"FREIGHT\n{m(freight)}", f"TAX\n{m(tax)}", f"TOTAL DUE\n{m(grand)}", box=True))
    return pdf, bill(no, d, d + timedelta(30), "METRO FASTENER & MRO", po, rows, tax, freight, sub, grand)


# ------------------------------------------------------------------ freight bills

def freight(pro: str, bol: str, carrier: str, d: date, ship: date | None, due: date | None, weight: int, cls: str, charges: list[tuple[str, str, float]]) -> dict:
    return {"header": {"pro_number": pro, "bol_number": bol, "carrier_name": carrier, "invoice_date": d.isoformat(), "ship_date": ship.isoformat() if ship else None,
                       "due_date": due.isoformat() if due else None, "weight_lb": weight, "freight_class": cls, "total_due": round(sum(c[2] for c in charges), 2)},
            "lines": [{"charge_type": c[0], "amount": c[2]} for c in charges]}


def _charges(k: Maker, names: dict[str, str]) -> tuple[list[tuple[str, str, float]], int, str]:
    weight, cls = k.r.randint(200, 9800), k.r.choice(["50", "60", "70", "85", "125"])
    line = round(weight * k.r.uniform(0.11, 0.34) + 90, 2)
    out = [("linehaul", names["linehaul"], line), ("discount", names["discount"], -round(line * 0.4, 2)), ("fuel", names["fuel"], round(line * 0.17, 2))]
    if k.r.random() < 0.6:
        out.append(("liftgate", names["liftgate"], 68.0))
    return out, weight, cls


def cardinal(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look(accent="#9b1c1c")
    d = k.day()
    ch, w, cls = _charges(k, {"linehaul": "Linehaul", "discount": "Contract discount 40%", "fuel": "Fuel surcharge", "liftgate": "Liftgate at delivery"})
    if i < 3 and len(ch) == 3 and i == 0:
        ch.append(("liftgate", "Liftgate at delivery", 68.0))
    if i == 7:
        ch.append(("reweigh", "Reweigh and inspection", 27.5))
    pro, bol, to = f"512-{k.r.randint(100000, 999999)}", f"BOL-{k.r.randint(440000, 459999)}", k.r.choice(PLACES)
    pdf = L.pdf(L.side("<b><font size=14>CARDINAL FREIGHT LINES</font></b>\nPO Box 5510, Memphis TN 38101", f"<b>FREIGHT INVOICE</b>\nPRO number {pro}\nInvoice date {us(d)}\nDue date {us(d + timedelta(30))}"), 0,
                L.side("SHIPPER\nExample Manufacturing Co\n100 Factory Way\nPeoria IL 61602", f"CONSIGNEE\n{to[0].replace('&', '&amp;')}\n{to[1]}\n{to[2]} {to[3]} {to[4]}", f"Bill of lading {bol}\nPicked up {us(d - timedelta(3))}\nWeight {w:,} lb\nClass {cls}"), 0,
                L.table(["Charge", "Amount"], [[c[1], m(c[2])] for c in ch], [330, 100]), 0, L.text(f"<b>TOTAL DUE USD {m(sum(c[2] for c in ch))}</b>"))
    return pdf, freight(pro, bol, "CARDINAL FREIGHT LINES", d, d - timedelta(3), d + timedelta(30), w, cls, ch)


def sable(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look("Courier", 9, "#000000")
    d = k.day()
    ch, w, cls = _charges(k, {"linehaul": "LINEHAUL CHARGES", "discount": "LESS DISCOUNT", "fuel": "FUEL SURCHG", "liftgate": "LIFTGATE SVC"})
    pro, bol, to = f"{k.r.randint(70000000, 79999999)}", f"BOL-{k.r.randint(440000, 459999)}", k.r.choice(PLACES)
    pdf = L.pdf(L.text("SABLE MOTOR EXPRESS", "h"), L.side(f"PRO {pro}", f"BILL DATE {d.strftime('%m-%d-%Y')}", f"SHIPPER NO {bol}"), 0,
                L.text(f"FROM EXAMPLE MANUFACTURING CO, PEORIA IL    TO {to[0].upper().replace('&', '&amp;')}, {to[2].upper()} {to[3]}"), L.text(f"WEIGHT {w} LB    CLASS {cls}"), 0,
                L.table(["DESCRIPTION OF CHARGES", "USD"], [[c[1], m(c[2])] for c in ch], [320, 100]), 0, L.text(f"PAY THIS AMOUNT {m(sum(c[2] for c in ch))}", "b"))
    return scan(pdf, rotate=k.r.uniform(-1.0, 1.0)), freight(pro, bol, "SABLE MOTOR EXPRESS", d, None, None, w, cls, ch)


# ------------------------------------------------------------------ customer orders

def order(no: str, d: date, cust: str, ship: tuple, need: date, sub: float | None, rows: list, **more) -> dict:
    return {"header": {"po_number": no, "po_date": d.isoformat(), "customer_name": cust, "ship_to.line1": ship[1], "ship_to.city": ship[2], "ship_to.postal_code": ship[4],
                       "requested_ship_date": need.isoformat(), "order_total": sub, **more},
            "lines": [{"quantity": r[2], "unit_price": r[3], "extended_price": round(r[2] * r[3], 2), "uom": r[4], "description": r[1]} | ({"vendor_item_number": r[0]} if len(r) < 6 else {}) for r in rows]}


def harbor(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look(size=8.5, accent="#0b6e4f")
    d = k.day()
    rows = [(*g, k.r.choice(["EA", "BX", "CS"])) for g in k.goods(k.r.randint(18, 36))]
    no, need, to = f"HB-{k.r.randint(30000, 39999)}", d + timedelta(k.r.randint(10, 40)), ("Harborview Equipment, Dock 4", "19 Pier Ave", "Tacoma", "WA", "98421")
    sub = total(rows)
    note = [0, L.text("BUYER CHANGE: line 3 is cancelled. Do not ship it. The total will be corrected on the revised order.", "b")] if i == 7 else []
    table = [[str(n), r[0], r[1], str(r[2]), r[4], m(r[3]), m(r[2] * r[3])] for n, r in enumerate(rows, 1)]
    pdf = L.pdf(L.side("<b><font size=14>Harborview Equipment</font></b>", f"<b>PURCHASE ORDER</b>\nPO number: {no}\nOrder date: {us(d)}\nRequired ship date: {us(need)}"), 0,
                L.side("Vendor\n" + US, f"Ship to\n{to[0]}\n{to[1]}\n{to[2]}, {to[3]} {to[4]}", f"Payment terms: Net 30\nShip via: {k.r.choice(['Best way', 'FedEx Freight'])}"), 0,
                L.table(["Ln", "Your item", "Description", "Qty", "UM", "Unit price", "Extension"], table, [25, 85, 200, 40, 30, 65, 75]), 0, L.text(f"<b>Order total {m(sub)}</b>"), *note)
    return pdf, order(no, d, "Harborview Equipment", to, need, sub, rows)


def vertex(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look("Times-Roman", 10, "#222266", grid=True)
    d = k.day()
    rows = [(*g, "EA") for g in k.goods(k.r.randint(2, 9), 90)]
    no, need, to = f"{k.r.randint(8000000, 8999999)}", d + timedelta(k.r.randint(10, 40)), k.r.choice(PLACES)
    sub = total(rows)
    table = [[r[0], r[1], f"{r[2]} EA", m(r[3]), m(r[2] * r[3])] for r in rows]
    pdf = L.pdf(L.text("VERTEX PROCESS SYSTEMS", "h"), L.text("Purchase order", "b"), 0, L.side(f"P.O. No. {no}", f"Date {d.strftime('%d %b %Y')}", f"Ship by {need.strftime('%d %b %Y')}"), 0,
                L.side("To\n" + US, f"Deliver to\n{to[0].replace('&', '&amp;')}\n{to[1]}\n{to[2]}, {to[3]} {to[4]}"), 0,
                L.table(["Supplier part", "Description", "Quantity", "Each", "Total"], table, [95, 220, 60, 70, 85]), 0, L.text(f"Total USD {m(sub)}", "b"))
    return scan(pdf, rotate=k.r.uniform(-1.3, 1.3)), order(no, d, "VERTEX PROCESS SYSTEMS", to, need, sub, rows)


def lumen(k: Maker, i: int) -> tuple[bytes, dict]:
    L = Look(size=9, accent="#5b2a86", grid=False)
    d = k.day()
    rows = [(*g, k.r.choice(["each", "box"])) for g in k.goods(k.r.randint(1, 6), 200)]
    no, need, to = f"LUM{k.r.randint(100, 999)}-{k.r.randint(10, 99)}", d + timedelta(k.r.randint(10, 40)), PLACES[(i * 2) % 6 if i < 7 else 5]
    sub = total(rows)
    where = f"{to[0].replace('&', '&amp;')}\n{to[1]}\n{to[2]}, {to[3]} {to[4]}"
    if i == 7:
        to = ("Lumen Field Office", "901 Congress Ave, Suite 300", "Austin", "TX", "78701")
        where = "Lumen Field Office c/o Dana Ruiz\n901 Congress Ave, Suite 300\nAustin, TX 78701\nCall (512) 555-0177 before delivery"
    table = [[f"{r[1]} ({r[0]})", str(r[2]), r[4], f"${m(r[3])}", f"${m(r[2] * r[3])}"] for r in rows]
    pdf = L.pdf(L.side("<b><font size=16>lumen works</font></b>", f"Order {no}\nPlaced {d.strftime('%B %d, %Y')}\nPlease ship by {need.strftime('%B %d, %Y')}"), 0,
                L.side(f"<b>Deliver to</b>\n{where}", f"<b>Supplier</b>\n{US}"), 0, L.table(["What", "How many", "Unit", "Price", "Line total"], table, [270, 55, 45, 70, 85]), 0,
                L.text(f"<b>Order value ${m(sub)}</b>"), L.text(f"Questions? {k.r.choice(['Ana', 'Marcus', 'Priya'])} in purchasing, orders@lumenworks.example", "small"))
    t = order(no, d, "lumen works", to, need, sub, rows)
    if i == 7:
        t["header"].pop("ship_to.line1")  # one line or two: both are right
    return pdf, t


FORMS = {"delta": (delta, "vendor_invoice"), "rhein": (rhein, "vendor_invoice"), "orchard": (orchard, "vendor_invoice"), "metro": (metro, "vendor_invoice"),
         "cardinal": (cardinal, "freight_invoice"), "sable": (sable, "freight_invoice"),
         "harbor": (harbor, "purchase_order"), "vertex": (vertex, "purchase_order"), "lumen": (lumen, "purchase_order")}


def main() -> None:
    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    truth = {}
    for n, (name, (make, dtype)) in enumerate(FORMS.items()):
        k = Maker(name, SEED + n)
        for i in range(8):
            pdf, t = make(k, i)
            (docs / f"{name}_{i + 1}.pdf").write_bytes(pdf)
            truth[f"{name}_{i + 1}"] = {"file": f"docs/{name}_{i + 1}.pdf", "form": name, "document_type": dtype, "learn": i < 3,
                                        "must_hold": i == 7 and name in ("rhein", "harbor"), **t}
    (ROOT / "truth.json").write_text(json.dumps(truth, indent=1) + "\n")
    print(len(truth), "documents")


if __name__ == "__main__":
    main()
