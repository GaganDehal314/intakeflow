"""The rest of a busy week for the four demos of make_poc_sets.py: more senders, and paper in worse shape.

Orders arrive as a mail with no attachment, a spreadsheet, a form filled in with a pen, a phone picture, a fax. Each function
returns name -> (file or Mail, label). The values and the labels still come from one place, the builders in make_poc_sets.py;
here are only the new layouts, what happened to the paper (wear.py) and which mistake was planted where.
"""

from __future__ import annotations

import io
import random
from collections.abc import Callable
from datetime import datetime
from typing import Any, NamedTuple

from make_bol_set import Sheet
from make_packs import Look
from reportlab.lib.pagesizes import A4, letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from wear import FONTS, fax, marker, paper, pen, phone, ring, stamp, tick

pdfmetrics.registerFont(TTFont("Kalam", str(FONTS / "Kalam-Regular.ttf")))
pdfmetrics.registerFont(TTFont("Reenie", str(FONTS / "ReenieBeanie.ttf")))

Docs = dict[str, tuple[Any, dict]]
SENT = "exported"


class Mail(NamedTuple):
    """An order somebody typed into the mail itself."""

    sender: str
    subject: str
    text: str


def workbook(rows: list[list[Any]], title: str) -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for r in rows:
        ws.append(r)
    wb.properties.created = wb.properties.modified = datetime(2026, 12, 14)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write_in(s: Sheet, x: float, y: float, text: Any, font: str = "Kalam", size: float = 13, tilt: float = 0.6, ink: tuple = (0.08, 0.12, 0.45)) -> None:
    s.c.saveState()
    s.c.setFillColorRGB(*ink)
    s.c.setFont(font, size)
    s.c.translate(x, s.h - y)
    s.c.rotate(tilt)
    s.c.drawString(0, 0, str(text))
    s.c.restoreState()


# ================================================================== food_orders


def food_pad(o: dict) -> bytes:
    """A pad of printed slips, filled in at the bar. No prices: the buyer trusts the list."""
    s = Sheet(A4)
    s.box(36, 36, 523, 60, 0.95)
    s.text(48, 60, "CASA OLMEDO HOSTELERÍA S.L.", "Helvetica-Bold", 15)
    s.text(48, 78, f"NIF {o['tax']}   Compras: Mercado de Abastos 3, 23700 Linares (Jaén)", size=9)
    s.text(548, 60, "NOTA DE PEDIDO", "Helvetica-Bold", 13, right=True)
    for x, y, t, v in ((48, 126, "Nº", o["no"]), (190, 126, "Fecha", o["day"](o["date"])), (350, 126, "Servir el", o["day"](o["want"])), (48, 156, "Proveedor", "Example Olive Oil Co."), (48, 186, "Entregar en", f"{o['to'][1]}, {o['to'][4]} {o['to'][2]}")):
        s.text(x, y, t, size=9)
        write_in(s, x + (64 if x == 48 and t != "Nº" else 44), y + 1, v, "Kalam", 13)
        s.rule(x + 42, y + 5, 548 if t in ("Proveedor", "Entregar en") else x + 140, 0.4)
    y = s.table(48, 210, [("Cant.", 60), ("Envase", 74), ("Referencia", 110), ("Artículo", 256)], [], min_rows=12, size=10, pad=13)
    for i, r in enumerate(o["rows"]):
        top = 210 + 25.5 + 25.5 * i + 18
        for v, x in ((r["qty"], 62), (r["uom"], 114), (r["ref"], 188), (r["name"], 296)):
            write_in(s, x, top, v, "Kalam", 12.5, 0.4)
    s.text(48, y + 34, "Firma", size=9)
    write_in(s, 90, y + 36, "M. Olmedo", "Hand", 22, 3)
    return s.pdf()


def food_mail_it(o: dict) -> Mail:
    lines = "\n".join(f"- {r['qty']} {r['uom']} {r['name']} (cod. {r['ref']})" for r in o["rows"])
    return Mail("ordini@gastronomiavento.example", f"Ordine {o['no']}", f"""Buongiorno,

vi mando il nostro ordine n. {o['no']} del {o['day'](o['date'])}:

{lines}

Consegna entro il {o['day'](o['want'])}, come sempre in {o['to'][1]}, {o['to'][4]} {o['to'][2]} ({o['to'][3]}). Ai prezzi concordati.

Grazie e buon lavoro,
Chiara Bassi
Gastronomia Vento S.r.l.
P. IVA {o['tax']}""")


def food_long(o: dict) -> bytes:
    """A chain's central buying office: two pages, everything in small print, the articles under their own codes too."""
    n = o["n"]
    L = Look(size=8, accent="#1b4d8f", page=A4)
    rows = [[i * 10, r["ean"], f"H{70210 + i * 7}", f"{r['name']}\nLote según albarán, consumo preferente mín. 12 meses\nPalé: capas completas, ref. prov. {r['ref']}", n(r["qty"], 0), r["uom"], n(r["price"]), n(r["disc"], 1), n(r["amount"])] for i, r in enumerate(o["rows"], 1)]
    head = L.side(f"<b><font size=13>{o['name']}</font></b>\nCentral de Compras\nAvda. del Puerto 220, 46024 Valencia\nCIF {o['tax']}", f"<b><font size=12>PEDIDO A PROVEEDOR</font></b>\nPedido {o['no']}\nEmisión {o['day'](o['date'])}\nFecha de entrega {o['day'](o['want'])}\nProveedor 004417 Example Olive Oil Company")
    cols, w = ["Pos", "EAN", "Cód. int.", "Artículo", "Cant.", "Ud.", "Precio", "Dto %", "Neto"], [28, 70, 44, 176, 36, 36, 42, 38, 56]
    where = L.text(f"<b>Plataforma de entrega:</b> {o['to'][0]}, {o['to'][1]}, {o['to'][4]} {o['to'][2]} ({o['to'][3]})   Muelle 14, de 6:00 a 11:00")
    cut = min(12, len(rows) - 3)
    return L.pdf(head, 0, where, 0, L.table(cols, rows[:cut], w), 0, L.text("Suma y sigue en la hoja 2", "small"), "page", L.text(f"{o['name']}   Pedido {o['no']}   Hoja 2 de 2", "b"), 0, L.table(cols, rows[cut:], w), 0,
                 L.text(f"<b>IMPORTE NETO DEL PEDIDO {n(o['total'])} EUR</b>, impuestos no incluidos"), 0,
                 L.text("Condiciones: mercancía paletizada en europalé, altura máxima 1,60 m. Etiqueta SSCC en cada palé. La entrega fuera de la franja horaria se podrá rechazar. El albarán debe llevar el número de pedido y el código de proveedor. No se admiten sustituciones de artículos sin autorización escrita de la Central de Compras.", "small"))


def food_sheet(o: dict) -> bytes:
    return workbook([[o["name"]], ["Purchase order", o["no"]], ["Raised", o["date"]], ["Wanted by", o["want"]], ["VAT", o["tax"]], ["Deliver to", ", ".join(x for x in (*o["to"][:3], o["to"][4]) if x)], ["Prices", "EUR per case, before discount"], [],
                     ["Your code", "Barcode", "Product", "Cases", "Unit", "Price", "Disc %", "Line total"], *[[r["ref"], r["ean"], r["name"], r["qty"], r["uom"], r["price"], r["disc"], r["amount"]] for r in o["rows"]], [], ["Order total", *[None] * 6, o["total"]]], "PO")


def food(order: Callable, oil: Callable, table: dict, shops: dict, ean: dict) -> Docs:
    """30 more orders. `mistake` names the rule that has to speak up."""
    draw = {"olmedo": food_pad, "vento": food_mail_it, "levante": food_long, "harrow": food_sheet}
    bare = {"olmedo", "vento"}  # these never print a price
    seen: dict[str, int] = {}

    def make(shop: str, no: str, date: str, want: str, n: int, seed: int, mistake: str = "", finish: Callable | None = None) -> None:
        rng = random.Random(seed)
        unit = "CT" if shops[shop][7] else "UD"
        lines = []
        for ref in sorted(rng.sample(list(table), n), key=list(table).index):
            layer, per = table[ref][5], table[ref][4]
            cases = layer * rng.choice([1, 1, 2, 2, 3, 4, 6])
            lines.append(oil(ref, cases if unit == "CT" else cases * per, unit))
        bad, promo, flags, status = lines[rng.randrange(n)], None, (mistake,) if mistake else (), None
        own = round(table[bad["ref"]][6] * (table[bad["ref"]][4] if unit == "CT" else 1), 2)
        if mistake == "price_differs":
            bad["price"] = round(own * 0.94, 2)
        elif mistake == "discount_too_high":
            bad["disc"] = shops[shop][6] + 5
        elif mistake == "promotion_over":
            promo = "OTOÑO26"
        elif mistake == "barcode_wrong":
            e = ean[bad["ref"]]
            bad["ean"] = e[:10] + str((int(e[10]) + 3) % 10) + e[11:]
        elif mistake == "not_full_layers":
            bad["qty"] += 3
            status = SENT
        seen[shop] = seen.get(shop, 0) + 1
        out[f"{shop}_{seen[shop] + 4}"] = order(shop, no, date, want, lines, flags, promo=promo, status=status, draw=draw.get(shop), priced=shop not in bare, finish=finish)

    out: Docs = {}
    make("olmedo", "0412", "2026-12-07", "2026-12-11", 4, 1, finish=lambda p: phone(p, folds=(0.5,), seed=11, desk=(96, 62, 38)))
    make("olmedo", "0413", "2026-12-09", "2026-12-15", 3, 2, finish=lambda p: phone(p, [ring(0.66, 0.7)], seed=12, desk=(40, 44, 50), turn=-0.6))
    make("olmedo", "0415", "2026-12-14", "2026-12-18", 5, 3, "not_full_layers", finish=lambda p: phone(p, folds=(0.33, 0.66), seed=13, desk=(120, 108, 92)))
    make("olmedo", "0418", "2026-12-16", "2026-12-21", 4, 4, finish=lambda p: paper(p, [ring(0.08, 0.72)], 1.4, (0.5,), seed=14, tone=(250, 246, 232)))
    make("olmedo", "0419", "2026-12-17", "2026-12-22", 6, 5, finish=lambda p: phone(p, folds=(-0.5,), seed=15, desk=(70, 74, 66), turn=0.4))
    make("vento", "88/26", "2026-12-07", "2026-12-14", 3, 6)
    make("vento", "90/26", "2026-12-10", "2026-12-17", 4, 7)
    make("vento", "93/26", "2026-12-14", "2026-12-21", 2, 8)
    make("vento", "95/26", "2026-12-17", "2026-12-23", 5, 9)
    make("levante", "7700412230", "2026-12-07", "2026-12-14", 17, 10)
    make("levante", "7700412388", "2026-12-10", "2026-12-17", 20, 11, "price_differs")
    make("levante", "7700412507", "2026-12-14", "2026-12-21", 18, 12, finish=lambda p: paper(p, {1: [stamp(0.6, 0.02, "RECIBIDO 14 DIC 2026", "blue", 3), tick(0.955, 0.28), tick(0.955, 0.33)], 2: [pen(0.1, 0.62, "ok  Lucía", 40)]}, 0.8, (0.5,), seed=16))
    make("levante", "7700412611", "2026-12-16", "2026-12-23", 19, 13, "discount_too_high")
    make("levante", "7700412640", "2026-12-17", "2026-12-28", 14, 14, "barcode_wrong", finish=lambda p: paper(p, {1: [stamp(0.58, 0.02, "RECIBIDO 17 DIC 2026", "blue", -4)]}, -0.9, seed=17, color=False))
    make("harrow", "HF-3307", "2026-12-08", "2027-01-05", 6, 15)
    make("harrow", "HF-3312", "2026-12-11", "2027-01-05", 5, 16, "price_differs")
    make("harrow", "HF-3318", "2026-12-15", "2027-01-11", 8, 17)
    make("sol", "4500117902", "2026-12-07", "2026-12-14", 7, 18)
    make("sol", "4500117958", "2026-12-08", "2026-12-15", 9, 19, finish=lambda p: paper(p, [stamp(0.3, 0.03, "ENTRADA\n08 DIC 2026", "red", 8), marker(0.075, 0.262, 0.4)], 1.1, seed=18))
    make("sol", "4500118011", "2026-12-10", "2026-12-17", 6, 20, "promotion_over")
    make("sol", "4500118097", "2026-12-11", "2026-12-18", 8, 21)
    make("norte", "26/0961", "2026-12-07", "2026-12-15", 5, 22, finish=lambda p: fax(p, sender="07/12/26 11:42  DINORAL", seed=2))
    make("norte", "26/0969", "2026-12-09", "2026-12-17", 4, 23, finish=lambda p: fax(p, sender="09/12/26 08:15  DINORAL", seed=3, tilt=-0.8))
    make("norte", "26/0975", "2026-12-10", "2026-12-18", 6, 24, "discount_too_high", finish=lambda p: fax(p, sender="10/12/26 17:58  DINORAL", seed=4, tilt=0.9))
    make("lago", "OA-2026-7640", "2026-12-08", "2026-12-16", 7, 25)
    make("lago", "OA-2026-7688", "2026-12-10", "2026-12-18", 9, 26, "barcode_wrong")
    make("borgo", "1174", "2026-12-08", "2026-12-18", 5, 27, finish=lambda p: phone(p, folds=(0.5, -0.5), seed=19, desk=(92, 88, 84), turn=-0.8))
    make("borgo", "1181", "2026-12-11", "2026-12-21", 4, 28, "price_differs", finish=lambda p: paper(p, [stamp(0.62, 0.6, "ORDINE\nTELEFONATO\nCONFERMATO", "green", 9), pen(0.1, 0.55, "urgente!", 44, "red", 6)], -1.3, seed=20))
    make("fen", "FFF-20377", "2026-12-08", "2027-01-04", 6, 29)
    make("fen", "FFF-20395", "2026-12-10", "2027-01-05", 7, 30)
    return out


# ================================================================== travel_retail_orders


def ferry_sheet(o: dict) -> bytes:
    """The buyer's own workbook, with a column nobody else needs."""
    return workbook([[o["name"], None, None, "ORDER"], [], ["Order no", o["no"]], ["Order date", o["date"]], ["On board by", o["want"]], ["Ship to", ", ".join(o["to"][:3])], ["All prices in", o["currency"]], [],
                     ["Shelf", "EAN", "Article", "Supplier code", "Qty", "Unit", "Unit price", "Line value"], *[[f"D{7 + i % 3}-{i:02d}", r["ean"], r["name"], r["code"], r["qty"], r["uom"], r["price"], r["amount"]] for i, r in enumerate(o["rows"], 1)],
                     [], [None] * 6 + ["Sum", o["total"]]], "Order")


def airport_long(o: dict) -> bytes:
    L = Look(size=8, accent="#a3341f", page=A4)
    rows = [[f"{i:03d}", r["code"], r["ean"], f"{r['name']}\nHS code and origin on the packing list. Store {1 + i % 4}, shelf {10 + i}", r["qty"], r["uom"], f"{r['price']:,.2f}", f"{r['amount']:,.2f}"] for i, r in enumerate(o["rows"], 1)]
    cols, w = ["Item", "Supplier ref.", "Barcode", "Description", "Qty", "UoM", "Price", "Amount"], [32, 56, 74, 190, 32, 32, 46, 62]
    cut = min(14, len(rows) - 3)
    return L.pdf(L.side(f"<b><font size=15>{o['name']}</font></b>\nJorge Chávez International Airport, Callao, Peru", f"<b><font size=12>ORDEN DE COMPRA / PURCHASE ORDER</font></b>\n{o['no']}\nIssued {o['day'](o['date'])}\nRequired {o['day'](o['want'])}"), 0,
                 L.side(f"<b>Ship to</b>\n{o['to'][0]}\n{o['to'][1]}\n{o['to'][2]}", f"<b>Supplier</b>\nExample Travel Retail Supply\nPrices in {o['currency']}, FCA Antwerp", box=True), 0, L.table(cols, rows[:cut], w), 0, L.text("Continued on page 2", "small"), "page",
                 L.text(f"{o['name']}   {o['no']}   page 2", "b"), 0, L.table(cols, rows[cut:], w), 0, L.text(f"<b>TOTAL {o['currency']} {o['total']:,.2f}</b>"), 0,
                 L.text("Goods must arrive with at least 9 months of shelf life. Tester units are to be invoiced separately at zero value. Outer cartons show our order number and the supplier reference. Back orders are not accepted.", "small"))


def shop_form(o: dict) -> bytes:
    """An order form printed by the shop and filled in at the counter."""
    s = Sheet(A4)
    s.text(36, 54, "Coral Bay Airport Shops", "Times-Bold", 19)
    s.text(36, 70, "Amílcar Cabral International Airport, Sal, Cabo Verde", "Times-Roman", 10)
    s.text(559, 54, "ORDER FORM", "Times-Bold", 14, right=True)
    for x, y, t, v in ((36, 104, "Order no.", o["no"]), (230, 104, "Date", o["day"](o["date"])), (390, 104, "Needed by", o["day"](o["want"])), (36, 132, "Deliver to", f"{o['to'][0]}, {o['to'][1]}, {o['to'][2]}"), (36, 160, "Currency", o["currency"])):
        s.text(x, y, t, "Times-Roman", 10)
        write_in(s, x + 58, y, v, "Kalam", 12.5)
        s.rule(x + 54, y + 4, 559 if t == "Deliver to" else x + 170, 0.4)
    y = s.table(36, 184, [("Barcode", 104), ("Article", 222), ("Qty", 46), ("Unit", 44), ("Price", 48), ("Value", 59)], [], "Times-Roman", 10, min_rows=11, pad=14)
    for i, r in enumerate(o["rows"]):
        top = 184 + 26.5 + 26.5 * i + 18
        for v, x, z in ((r["ean"], 40, 11.5), (r["name"], 144, 10.5), (r["qty"], 370, 13), (r["uom"], 412, 12), (f"{r['price']:.2f}", 456, 11.5), (f"{r['amount']:.2f}", 501, 11.5)):
            write_in(s, x, top, v, "Kalam", z, 0.3)
    s.text(420, y + 24, "Total", "Times-Bold", 11)
    write_in(s, 462, y + 25, f"{o['total']:.2f} {o['currency']}", "Kalam", 14)
    s.text(36, y + 60, "Shop manager", "Times-Roman", 10)
    write_in(s, 110, y + 62, "Dulce Évora", "Hand", 23, 3)
    return s.pdf()


def ferry_mail(o: dict) -> Mail:
    lines = "\n".join(f"{r['qty']} {r['uom']}  {r['code']}  {r['name']}  at {r['price']:.2f}" for r in o["rows"])
    return Mail("purchasing@nordlysferry.example", f"New order {o['no']}", f"""Hi,

Please book this for us, our order number is {o['no']}, dated {o['day'](o['date'])}. Everything in {o['currency']}.

{lines}

That comes to {o['total']:,.2f} {o['currency']}. We need it on board by {o['day'](o['want'])}. Ship to {o['to'][0]}, {o['to'][1]}, {o['to'][2]}.

Best regards,
Signe Dahl
Nordlys Ferry Shops AB""")


def travel(order: Callable, good: Callable, table: dict, operators: dict, ean: dict, price_of: Callable) -> Docs:
    draw = {"andes": airport_long, "coral": shop_form, "nordlys": ferry_sheet}
    seen: dict[str, int] = {}
    out: Docs = {}

    def make(op: str, no: str, date: str, want: str, n: int, seed: int, mistake: str = "", finish: Callable | None = None, mail: bool = False, cases: bool = False) -> None:
        rng = random.Random(seed)
        own, currency = operators[op][3], None
        codes = [c for c, g in table.items() if not g[4]]
        lines = []
        for c in sorted(rng.sample(codes, n), key=codes.index):
            packs = rng.choice([1, 2, 2, 3, 4, 5, 6])
            lines.append(good(c, packs if cases else packs * table[c][2], "CASE" if cases else "PCS"))
        bad = lines[rng.randrange(n)]
        if mistake == "price_differs":
            bad["price"] = round(price_of(bad["code"], own) * (table[bad["code"]][2] if cases else 1) * 0.92, 2)
        elif mistake == "broken_case":
            bad["qty"] += 1
        elif mistake == "wrong_currency":
            currency = "EUR" if own == "USD" else "USD"
        elif mistake == "barcode_wrong":
            e = ean[bad["code"]]
            bad["ean"] = e[:7] + str((int(e[7]) + 2) % 10) + e[8:]
        elif mistake == "item_replaced":
            bad.update(good("PF-1010", 24))
        elif mistake == "ordered_twice":
            lines.append(dict(lines[0]))
        seen[op] = seen.get(op, 0) + 1
        out[f"{op}_{seen[op] + 5}"] = order(op, no, date, want, lines, (mistake,) if mistake else (), currency=currency, draw=ferry_mail if mail else draw.get(op), finish=finish)

    make("nordlys", "NFS-26118", "2026-12-07", "2027-01-04", 6, 41)
    make("nordlys", "NFS-26121", "2026-12-08", "2027-01-05", 9, 42, "broken_case")
    make("nordlys", "NFS-26127", "2026-12-10", "2027-01-08", 3, 43, mail=True)
    make("nordlys", "NFS-26133", "2026-12-14", "2027-01-11", 8, 44)
    make("nordlys", "NFS-26139", "2026-12-15", "2027-01-12", 4, 45, "price_differs", mail=True)
    make("nordlys", "NFS-26144", "2026-12-17", "2027-01-15", 11, 46, "ordered_twice")
    make("nordlys", "NFS-26145", "2026-12-17", "2027-01-15", 2, 47, mail=True)
    make("andes", "ADF-PO-90341", "2026-12-07", "2027-01-11", 18, 48)
    make("andes", "ADF-PO-90362", "2026-12-09", "2027-01-13", 20, 49, "price_differs")
    make("andes", "ADF-PO-90377", "2026-12-11", "2027-01-15", 16, 50, finish=lambda p: paper(p, {1: [stamp(0.36, 0.115, "APROBADO", "green", 7, 34)], 2: [pen(0.6, 0.5, "R. Quispe  11/12", 40)]}, 0.9, seed=31))
    make("andes", "ADF-PO-90390", "2026-12-14", "2027-01-18", 21, 51, "barcode_wrong")
    make("andes", "ADF-PO-90402", "2026-12-16", "2027-01-20", 17, 52, "wrong_currency")
    make("andes", "ADF-PO-90411", "2026-12-17", "2027-01-21", 19, 53, finish=lambda p: paper(p, {1: [stamp(0.36, 0.11, "APROBADO", "green", -5, 34), ring(0.72, 0.8)], 2: [pen(0.58, 0.52, "R. Quispe  17/12", 40)]}, -1.0, (0.5,), seed=32))
    make("coral", "CB 061", "2026-12-08", "2027-01-08", 4, 54, finish=lambda p: phone(p, seed=33, desk=(98, 70, 44)))
    make("coral", "CB 062", "2026-12-10", "2027-01-11", 5, 55, "broken_case", finish=lambda p: phone(p, folds=(0.5,), seed=34, desk=(54, 60, 66), turn=-0.7))
    make("coral", "CB 063", "2026-12-14", "2027-01-15", 3, 56, finish=lambda p: phone(p, [ring(0.7, 0.72)], seed=35, desk=(130, 116, 98), turn=0.5))
    make("coral", "CB 064", "2026-12-15", "2027-01-15", 6, 57, finish=lambda p: phone(p, folds=(0.33, 0.66), seed=36, desk=(74, 58, 46)))
    make("coral", "CB 065", "2026-12-17", "2027-01-18", 5, 58, "price_differs", finish=lambda p: phone(p, folds=(-0.5,), seed=37, desk=(60, 62, 58), turn=-0.5))
    make("gulf", "GGDF-55744", "2026-12-07", "2027-01-05", 8, 59)
    make("gulf", "GGDF-55762", "2026-12-09", "2027-01-07", 7, 60, finish=lambda p: fax(p, sender="09-12-26 13:20 GULF GATE DF", seed=5))
    make("gulf", "GGDF-55779", "2026-12-10", "2027-01-08", 9, 61, "item_replaced")
    make("gulf", "GGDF-55791", "2026-12-11", "2027-01-10", 6, 62)
    make("atoll", "AIS/26/298", "2026-12-07", "2027-01-04", 5, 63, finish=lambda p: phone(p, seed=38, desk=(88, 80, 70), turn=0.7))
    make("atoll", "AIS/26/303", "2026-12-09", "2027-01-06", 6, 64, "broken_case", finish=lambda p: paper(p, [stamp(0.6, 0.55, "CHECKED\nWAREHOUSE", "blue", 8)], 1.5, (0.5,), seed=39))
    make("atoll", "AIS/26/307", "2026-12-11", "2027-01-08", 4, 65, finish=lambda p: fax(p, sender="+960 555 0142   11/12/2026 09:03", seed=6, tilt=-0.7))
    make("savanna", "SAR-7060", "2026-12-07", "2027-01-05", 7, 66, cases=True)
    make("savanna", "SAR-7071", "2026-12-09", "2027-01-07", 8, 67, "price_differs", cases=True)
    make("savanna", "SAR-7084", "2026-12-10", "2027-01-08", 6, 68, finish=lambda p: fax(p, sender="10/12/26 16:31 SAVANNA AIRPORT RETAIL", seed=7))
    make("savanna", "SAR-7090", "2026-12-11", "2027-01-11", 10, 69, cases=True)
    make("gulf", "GGDF-55848", "2026-12-17", "2027-01-18", 10, 70)
    return out


# ================================================================== invoice_matching


def printer_invoice(o: dict) -> bytes:
    """A dot-matrix printer on headed paper: the program that writes it is older than the clerk."""
    n = o["n"]
    s = Sheet(A4)
    s.text(48, 62, "VOSS", "Helvetica-Bold", 34, color="#12463a")
    s.text(48, 78, "Werkzeughandel e. K.   Inh. Dieter Voss", size=9, color="#12463a")
    s.text(547, 58, "Hafenstraße 71, 67061 Ludwigshafen", size=8.5, right=True)
    s.text(547, 70, f"USt-IdNr. {o['vat_id']}", size=8.5, right=True)
    s.rule(48, 88, 547, 1.4)
    f = "Courier"
    for i, t in enumerate(o["us"].split("\n")):
        s.text(56, 126 + 13 * i, t.upper(), f, 10.5)
    s.text(56, 200, f"RECHNUNG {o['no']}", "Courier-Bold", 13)
    s.text(330, 200, f"DATUM {o['day'](o['date'])}", f, 10.5)
    s.text(56, 216, f"BESTELLUNG {o['po']}      LIEFERSCHEIN {o['note']}", f, 10.5)
    s.text(56, 246, "MENGE  EH        BEZEICHNUNG                       EINZEL     GESAMT", f, 10.5)
    s.text(56, 254, "-" * 73, f, 10.5)
    y = 270
    for r in o["lines"]:
        what = r["what"].upper()[:33]
        s.text(56, y, f"{n(r['qty'], 0):>5}  {r['unit'].upper():<8} {what:<33} {n(r['price']):>7} {n(r['amount']):>10}", f, 10.5)
        tail = (f"MATERIAL {r['no']}" if r["no"] else "") + (f"   PREIS JE {r['per']} {r['unit'].upper()}" if r["per"] > 1 else "")
        s.text(56 + 6.3 * 16, y + 12, tail, f, 9.5)
        y += 28
    s.text(56, y, "-" * 73, f, 10.5)
    for t, v, b in (("NETTO EUR", o["net"], 0), (f"MWST {o['rate']:g} % EUR", o["tax"], 0), ("RECHNUNGSBETRAG EUR", o["gross"], 1)):
        y += 16
        s.text(300, y, t, "Courier-Bold" if b else f, 10.5)
        s.text(515, y, n(v), "Courier-Bold" if b else f, 10.5, right=True)
    y += 34
    s.text(56, y, (f"{o['sk_days']} TAGE {o['sk']:g} % SKONTO, " if o["sk"] else "") + f"{o['net_days']} TAGE NETTO", f, 10.5)
    return s.pdf()


def long_invoice(o: dict) -> bytes:
    n = o["n"]
    L = Look(size=8, accent="#5b2a86", page=A4)
    rows = [[i, r["no"] or "", r["what"] + (f"\nCharge 26-{1100 + 37 * i}, Zolltarif-Nr. auf Anfrage\nVerpackung: Einweg, restentleert zurück an Lieferant" if r["no"] else ""), n(r["qty"], 0), r["unit"], n(r["price"]), r["per"], n(r["amount"])] for i, r in enumerate(o["lines"], 1)]
    cols, w = ["Pos.", "Mat.-Nr. Kunde", "Bezeichnung", "Menge", "ME", "Preis", "je", "Betrag"], [32, 72, 200, 40, 48, 48, 26, 60]
    cut = min(12, len(rows) - 2)
    sub = sum(r["amount"] for r in o["lines"][:cut])
    return L.pdf(L.side(f"<b><font size=15>{o['name']}</font></b>\n{o['where']}", f"<b><font size=12>Rechnung {o['no']}</font></b>\nDatum {o['day'](o['date'])}\nLieferschein {o['note']}\nIhre Bestellnummer {o['po']}\nUSt-IdNr. {o['vat_id']}"), 0, L.text(o["us"]), 0,
                 L.table(cols, rows[:cut], w), 0, L.text(f"Übertrag {n(sub)}", "b"), "page", L.text(f"{o['name']}   Rechnung {o['no']}   Seite 2", "b"), 0, L.text(f"Übertrag von Seite 1: {n(sub)}"), 0, L.table(cols, rows[cut:], w), 0,
                 L.side("", f"Summe netto EUR {n(o['net'])}\nUmsatzsteuer {o['rate']:g} % EUR {n(o['tax'])}\n<b>Endbetrag EUR {n(o['gross'])}</b>"), 0,
                 L.text((f"Bei Zahlung innerhalb von {o['sk_days']} Tagen gewähren wir {o['sk']:g} % Skonto. " if o["sk"] else "") + f"Zahlungsziel {o['net_days']} Tage netto."), 0,
                 L.text("Gefahrstoffe dürfen nur von unterwiesenem Personal entladen werden. Sicherheitsdatenblätter liegen im Kundenportal. Leergut wird bei der nächsten Lieferung mitgenommen und gesondert gutgeschrieben.", "small"))


def severn_invoice(o: dict) -> bytes:
    n = lambda v, dec=2: f"{v:,.{dec}f}"  # noqa: E731
    L = Look("Times-Roman", 10.5, "#8a1c2b", page=A4)
    return L.pdf(L.side(f"<b><font size=17>{o['name']}</font></b>\n{o['where']}", f"<b>Sales invoice</b>\nNo. {o['no']}\n{o['day'](o['date'])}"), 0, L.side(f"<b>Invoice to</b>\n{o['us']}", f"Customer order {o['po']}\nDespatch note {o['note']}\nOur VAT reg. {o['vat_id']}"), 0,
                 L.table(["Part", "Goods", "Qty", "Each", "Value"], [[r["no"] or "", r["what"], f"{n(r['qty'], 0)} {r['unit']}", n(r["price"]), n(r["amount"])] for r in o["lines"]], [64, 232, 78, 64, 80]), 0,
                 L.side("", f"Goods EUR {n(o['net'])}\nVAT at {o['rate']:g}% EUR {n(o['tax'])}\n<b>Please pay EUR {n(o['gross'])}</b>"), 0, L.text(f"Terms: {o['net_days']} days from date of invoice, strictly net."))


def invoices(invoice: Callable, part: Callable, extra: Callable, ordered: Callable, parts: dict, suppliers: dict) -> Docs:
    draw = {"voss": printer_invoice, "hansa": long_invoice, "severn": severn_invoice}
    kinds = {"rhein": "V", "keller": "I", "borealis": "R", "voss": "I", "hansa": "C", "severn": "A"}
    names = {"rhein": "rheintal", "borealis": "borough"}
    seen: dict[str, int] = {}
    out: Docs = {}

    def make(sup: str, no: str, date: str, po: str, note: str, n: int, seed: int, mistake: str = "", finish: Callable | None = None) -> None:
        rng = random.Random(seed)
        own = [p for p in parts if p[0] == kinds[sup]]
        lines, rows = [], []
        for p in sorted(rng.sample(own, min(n, len(own))), key=own.index):
            qty = rng.choice([1, 2, 3, 4, 5, 8]) * (500 if parts[p][3] == 100 else 6 if parts[p][2] > 40 else 20)
            lines.append(part(p, qty))
            rows.append([p, qty, qty, 0])
        i = rng.randrange(len(lines))
        kw: dict[str, Any] = {}
        if mistake == "billed_more_than_received":
            rows[i][2] = round(rows[i][1] * 0.75)
        elif mistake == "price_above_order":
            lines[i]["price"] = round(lines[i]["price"] * 1.07, 2)
        elif mistake == "order_line_not_found":
            lines.append(extra("Energiezuschlag" if suppliers[sup][4] else "Energy surcharge", 68.0))
        elif mistake == "cash_discount_lost":
            kw["discount"] = (0, 0)
        elif mistake == "vat_rate":
            kw["vat"] = 7 if suppliers[sup][4] else 19
        elif mistake == "net_total_wrong":
            kw["wrong_total"] = 27
        elif mistake == "vat_number_wrong":
            v = suppliers[sup][3]
            kw["vat_id"] = v[:-1] + str((int(v[-1]) + 4) % 10)
        ordered(sup, po, *rows)
        seen[sup] = seen.get(sup, 0) + 1
        out[f"{names.get(sup, sup)}_{seen[sup] + 5}"] = invoice(sup, no, date, po, note, lines, (mistake,) if mistake else (), draw=draw.get(sup), finish=finish, **kw)

    def came(d: str, tilt: float = 6, x: float = 0.56, y: float = 0.72) -> tuple:
        return stamp(x, y, f"EINGEGANGEN\n{d}. DEZ. 2026", "red", tilt)

    make("voss", "260917", "2026-12-07", "4500870611", "31180", 3, 81, finish=lambda p: paper(p, [came("08"), pen(0.1, 0.76, "KSt 4120   sachl. richtig  Hb", 38)], 1.2, (0.33, 0.66), seed=51, tone=(252, 249, 238)))
    make("voss", "260925", "2026-12-08", "4500870640", "31197", 4, 82, "price_above_order", finish=lambda p: paper(p, [came("10", -5), pen(0.12, 0.74, "bitte prüfen!", 42, "red", 5)], -1.4, (0.33, 0.66), seed=52, tone=(252, 249, 238)))
    make("voss", "260931", "2026-12-10", "4500870688", "31204", 2, 83, finish=lambda p: phone(p, [came("11")], (0.33, 0.66), seed=53, desk=(84, 84, 88)))
    make("voss", "260940", "2026-12-14", "4500870733", "31219", 5, 84, "billed_more_than_received", finish=lambda p: paper(p, [came("15"), pen(0.1, 0.78, "Ware nicht vollständig?  Wd", 38)], 0.9, (0.5,), seed=54, tone=(252, 249, 238)))
    make("voss", "260946", "2026-12-15", "4500870790", "31226", 3, 85, "cash_discount_lost", finish=lambda p: paper(p, [came("16", 9)], -0.8, (0.33, 0.66), seed=55, tone=(252, 249, 238)))
    make("voss", "260952", "2026-12-16", "4500870811", "31233", 4, 86, finish=lambda p: phone(p, [came("17", 3), ring(0.1, 0.76)], (0.5,), seed=56, desk=(108, 78, 50), turn=-0.6))
    make("hansa", "HC-2611873", "2026-12-07", "4500870905", "LS 771204", 14, 87)
    make("hansa", "HC-2611902", "2026-12-08", "4500870917", "LS 771233", 16, 88, "price_above_order")
    make("hansa", "HC-2611940", "2026-12-10", "4500870933", "LS 771279", 12, 89, finish=lambda p: paper(p, {1: [came("11", 5, 0.34, 0.12), tick(0.95, 0.3), tick(0.95, 0.36)], 2: [pen(0.12, 0.6, "KSt 5210  Hb", 40)]}, 0.7, seed=57))
    make("hansa", "HC-2611981", "2026-12-11", "4500870958", "LS 771310", 15, 90, "billed_more_than_received")
    make("hansa", "HC-2612035", "2026-12-14", "4500871003", "LS 771352", 13, 91, "order_line_not_found")
    make("hansa", "HC-2612078", "2026-12-16", "4500871044", "LS 771398", 16, 92, finish=lambda p: paper(p, {1: [came("17", -4, 0.34, 0.12)], 2: [pen(0.12, 0.62, "ok  Wd 17/12", 40)]}, -0.9, (0.5,), seed=58, color=False))
    make("hansa", "HC-2612090", "2026-12-17", "4500871061", "LS 771415", 11, 93, "net_total_wrong")
    make("severn", "SA 55102", "2026-12-07", "4500870502", "D/8841", 3, 94)
    make("severn", "SA 55127", "2026-12-09", "4500870530", "D/8866", 5, 95, finish=lambda p: fax(p, sender="09 DEC 2026 10:27  SEVERN ABRASIVES  +44 1632 960017", seed=8))
    make("severn", "SA 55140", "2026-12-11", "4500870559", "D/8879", 4, 96, "vat_rate")
    make("severn", "SA 55163", "2026-12-15", "4500870577", "D/8902", 6, 97, "price_above_order", finish=lambda p: phone(p, [came("16", 7, 0.5, 0.66)], (0.5, -0.5), seed=59, desk=(66, 70, 76)))
    make("severn", "SA 55171", "2026-12-17", "4500870593", "D/8911", 4, 98)
    make("rhein", "RV-261142", "2026-12-07", "4500870400", "L-55702", 4, 99)
    make("rhein", "RV-261150", "2026-12-07", "4500870412", "L-55714", 5, 100, finish=lambda p: paper(p, [came("09", 4, 0.6, 0.62), pen(0.1, 0.66, "KSt 3300  Hb", 40), marker(0.55, 0.128, 0.24)], 1.0, (0.33, 0.66), seed=60))
    make("rhein", "RV-261163", "2026-12-08", "4500870427", "L-55731", 3, 101, "cash_discount_lost")
    make("rhein", "RV-261240", "2026-12-16", "4500870466", "L-55911", 5, 102, "vat_number_wrong", finish=lambda p: paper(p, [came("17", -7, 0.6, 0.62)], -1.1, seed=61))
    make("rhein", "RV-261248", "2026-12-17", "4500870479", "L-55920", 4, 103)
    make("keller", "2026-4380", "2026-12-07", "4500870310", "88052", 4, 104, finish=lambda p: fax(p, sender="07.12.26 15:12 KELLER INDUSTRIEBEDARF", seed=9, tilt=0.8))
    make("keller", "2026-4391", "2026-12-07", "4500870322", "88071", 3, 105, "price_above_order", finish=lambda p: paper(p, [came("09"), pen(0.12, 0.6, "Preis?", 46, "red", 8)], 1.3, (0.33, 0.66), seed=62))
    make("keller", "2026-4402", "2026-12-08", "4500870335", "88093", 5, 106, finish=lambda p: phone(p, [came("10", 5, 0.5, 0.6)], (0.33, 0.66), seed=63, desk=(90, 66, 44), turn=0.6))
    make("keller", "2026-4466", "2026-12-17", "4500870388", "88217", 4, 107, "net_total_wrong", finish=lambda p: paper(p, [came("18", 8)], -1.0, seed=64))
    make("borealis", "BR/11834", "2026-12-07", "4500870204", "DN 40071", 3, 108)
    make("borealis", "BR/11851", "2026-12-08", "4500870219", "DN 40090", 2, 109, "billed_more_than_received", finish=lambda p: fax(p, sender="BOROUGH REFRACTORIES 08-DEC-26 11:50", seed=10))
    make("borealis", "BR/11920", "2026-12-17", "4500870261", "DN 40172", 3, 110)
    return out


# ================================================================== long_orders


def rooms_order(o: dict) -> bytes:
    """Written by a designer: one heading per room with its own subtotal, the options in words under the model."""
    from itertools import groupby

    L = Look("Times-Roman", 9, "#3c4a2b", page=letter)
    n = lambda v: f"{v:,.2f}"  # noqa: E731
    w = [34, 64, 196, 36, 58, 38, 54, 60]
    body: list[Any] = []
    for room, group in groupby(o["lines"], key=lambda ln: ln["tag"][:2]):
        rows = list(group)
        body += [L.text(f"AREA {room}", "b"), L.table(["Line", "Model", "What and options", "Qty", "List", "Disc.", "Net", "Total"], [
            [r["line_number"], r["item_number"], r["description"] + "".join(f"\n{k}: {r[c]}" for k, c in (("Fabric", "fabric_code"), ("Finish", "finish_code")) if r[c]) + f"\nMark: {r['tag']}", r["quantity"], n(r["list_price"]), f"{r['discount_pct']:g} %", n(r["unit_price"]), n(r["extended_price"])]
            for r in rows], w), L.text(f"Subtotal area {room}: {n(sum(r['extended_price'] for r in rows))}", "small"), 0]
    return L.pdf(L.side(f"<b><font size=16>{o['name']}</font></b>\n{o['home'][1]}, {o['home'][2]} {o['home'][3]} {o['home'][4]}", f"<b><font size=12>Order {o['no']}</font></b>\n{o['day'](o['date'])}\nBased on quote {o['quote']}\nOn site by {o['day'](o['want'])}"), 0,
                 L.side("To\nExample Office Furniture", f"Deliver to\n{o['to'][0]}\n{o['to'][1]}\n{o['to'][2]}, {o['to'][3]} {o['to'][4]}", f"Project\n{o['project']}", box=True), 0, *body, L.text(f"<b>Order total before tax CAD {n(o['total'])}</b>"), 0,
                 L.text("Deliveries through the loading dock on the north side, 7:00 to 9:30 only. Protect the elevators. Nothing is to be left in the corridors overnight.", "small"))


def dealer_sheet(o: dict) -> bytes:
    return workbook([[o["name"]], ["PO", o["no"]], ["Date", o["date"]], ["Quote", o["quote"]], ["Delivery", o["want"]], ["Project", o["project"]], ["Ship to", f"{o['to'][0]}, {o['to'][1]}, {o['to'][2]}, {o['to'][3]} {o['to'][4]}"], [],
                     ["Line", "Model", "Description", "Fabric", "Finish", "Tag", "Qty", "List", "Disc %", "Net", "Extended"],
                     *[[r["line_number"], r["item_number"], r["description"], r["fabric_code"], r["finish_code"], r["tag"], r["quantity"], r["list_price"], r["discount_pct"], r["unit_price"], r["extended_price"]] for r in o["lines"]], [], ["Total", *[None] * 9, o["total"]]], "Order")


def change_mail(o: dict) -> Mail:
    said = []
    for r in o["rows"]:
        if r["action"] == "cancel":
            said.append(f"Line {r['line_number']}, {r['item_number']}: please cancel all {r['old_quantity']}.")
        elif r["action"] == "add":
            opts = ", ".join(x for x in (f"fabric {r['fabric_code']}" if r["fabric_code"] else "", f"finish {r['finish_code']}" if r["finish_code"] else "") if x)
            said.append(f"New line {r['line_number']}: {r['quantity']} x {r['item_number']}, {opts}, net {r['unit_price']:.2f} each.")
        else:
            new = ", ".join(x for x in (f"fabric now {r['fabric_code']}" if r["fabric_code"] else "", f"finish now {r['finish_code']}" if r["finish_code"] else "", f"deliver on {o['day'](r['delivery_date'])}" if r["delivery_date"] else "") if x)
            count = f"{r['old_quantity']} becomes {r['quantity']}" if r["old_quantity"] != r["quantity"] else f"quantity stays {r['quantity']}"
            said.append(f"Line {r['line_number']}, {r['item_number']}: {count}{', ' + new if new else ''}.")
    return Mail("orders@fourthstreetstudio.example", f"Change {o['n']} to our PO {o['po']}", f"Hello,\n\nsorry, the client changed their mind again. Reason: {o['reason']}. This is change no. {o['n']} to our purchase order {o['po']}, {o['day'](o['date'])}.\n\n"
                + "\n".join(said) + "\n\nEverything else stays as it is. Could you confirm today?\n\nThanks,\nPriya\nFourth Street Studio")


def change_slip(o: dict) -> bytes:
    """A change form filled in on site."""
    s = Sheet(letter)
    s.text(40, 54, "ALDERCREST INTERIORS LTD", "Helvetica-Bold", 15)
    s.text(572, 54, "SITE CHANGE FORM", "Helvetica-Bold", 13, right=True)
    for x, y, t, v in ((40, 92, "Purchase order", o["po"]), (300, 92, "Change no.", o["n"]), (430, 92, "Date", o["day"](o["date"])), (40, 122, "Reason", o["reason"])):
        s.text(x, y, t, size=9)
        write_in(s, x + (84 if x == 40 else 58 if x == 300 else 32), y + 1, v, "Kalam", 14)
        s.rule(x + (80 if x == 40 else 54 if x == 300 else 28), y + 5, {40: 280, 300: 415, 430: 572}[x] if t != "Reason" else 572, 0.4)
    y = s.table(40, 146, [("Line", 44), ("Model", 90), ("Qty was", 58), ("Qty now", 58), ("What changes", 282)], [], min_rows=8, size=10, pad=18)
    for i, r in enumerate(o["rows"]):
        top = 146 + 30.5 + 30.5 * i + 21
        what = {"cancel": "cancel", "add": "new line"}.get(r["action"], "")
        what = ", ".join(x for x in (what, f"fabric {r['fabric_code']}" if r["fabric_code"] else "", f"finish {r['finish_code']}" if r["finish_code"] else "", f"net {r['unit_price']:.2f}" if r["unit_price"] else "", f"deliver {o['day'](r['delivery_date'])}" if r["delivery_date"] else "") if x)
        for v, x in ((r["line_number"], 54), (r["item_number"], 90), ("-" if r["old_quantity"] is None else r["old_quantity"], 194), (r["quantity"], 252), (what or "quantity only", 296)):
            write_in(s, x, top, v, "Kalam", 14, 0.4)
    s.text(40, y + 40, "Site manager", size=9)
    write_in(s, 110, y + 42, "Tomasz Wren", "Hand", 24, 3)
    return s.pdf()


def long(order: Callable, change: Callable, furnish: Callable, models: dict) -> tuple[Docs, list[tuple]]:
    """20 more orders and changes, and the lines the changes refer to."""
    museum, bank, school = ("Harbourfront Museum", "231 Queens Quay W", "Toronto", "ON", "M5J 2G8"), ("Lakeshore Credit Union", "50 Burnhamthorpe Rd W", "Mississauga", "ON", "L5B 3C2"), ("Cedar Valley School Board", "2 Trillium Way", "Guelph", "ON", "N1H 6P1")
    clinic, law = ("Lakeview Family Clinic", "1440 Lakeshore Rd E", "Mississauga", "ON", "L5E 1G4"), ("Harbour Law LLP", "200 Bay St Fl 31", "Toronto", "ON", "M5J 2J5")

    def item(model: str, fabric: str | None = None, finish: str | None = None, **kw: Any) -> dict:
        return {"item_number": model, "description": models[model][1], "list_price": models[model][2], "fabric_code": fabric, "finish_code": finish, **kw}

    def rooms(seed: int, n: int, disc: float) -> list[dict]:
        out = furnish(seed, n, disc, "")
        for i, ln in enumerate(out):
            ln["tag"] = f"{'ABCDEFGH'[i // 8]}{1 + i // 8}-{ln['tag'][-2:]}"
        return out

    a, f, r, c = 46, 42, 48, 45
    docs = {
        "aldercrest_1": order("aldercrest", "AC-7741", "2026-12-07", "2027-04-12", "Q-87820", "Museum offices, level 2", museum, rooms(21, 44, a), draw=rooms_order),
        "aldercrest_2": order("aldercrest", "AC-7752", "2026-12-09", "2027-04-19", "Q-87861", "Museum education wing", museum, rooms(22, 38, a), ("fabric_not_offered", "list_price_old"),
                              {13: item("SC-2460", "F402"), 27: item("CH-450", "F214", "E05", list_price=799.0)}, draw=rooms_order),
        "aldercrest_3": order("aldercrest", "AC-7760", "2026-12-11", "2027-05-03", "Q-87902", "Credit union head office", bank, rooms(23, 56, a), draw=rooms_order,
                              finish=lambda p: paper(p, {1: [stamp(0.58, 0.155, "RECEIVED\nDEC 11 2026", "blue", 6)], 2: [tick(0.94, 0.2), tick(0.94, 0.31)], 3: [ring(0.1, 0.76)]}, 0.7, seed=71)),
        "aldercrest_4": order("aldercrest", "AC-7768", "2026-12-15", "2027-05-10", "Q-87940", "Credit union branches", bank, rooms(24, 30, a), ("fabric_missing",), {19: item("LG-300", None, "W24")}, draw=rooms_order),
        "aldercrest_5": order("aldercrest", "AC-7775", "2026-12-17", "2027-05-17", "Q-87966", "School board boardroom", school, rooms(25, 24, a), draw=rooms_order, finish=lambda p: paper(p, {1: [stamp(0.58, 0.155, "RECEIVED\nDEC 17 2026", "blue", -5), pen(0.72, 0.035, "rush, please", 40, "red", 4)]}, -0.9, (0.5,), seed=72)),
        "fourth_1": order("fourth", "4SS-1190", "2026-12-08", "2027-03-15", "Q-87833", "Clinic reception", clinic, furnish(26, 16, f, "R"), draw=dealer_sheet),
        "fourth_2": order("fourth", "4SS-1196", "2026-12-10", "2027-03-22", "Q-87877", "Law library", law, furnish(27, 27, f, "L"), ("discount_differs",), {8: {"discount_pct": 46.0}}, draw=dealer_sheet),
        "fourth_3": order("fourth", "4SS-1203", "2026-12-16", "2027-04-05", "Q-87951", "Museum shop", museum, furnish(28, 21, f, "S"), draw=dealer_sheet),
        "ridgeline_5": order("ridgeline", "RWI-30379", "2026-12-07", "2027-03-01", "Q-87811", "Harbour Law, reception", law, furnish(29, 19, r, "R"), finish=lambda p: fax(p, sender="2026-12-07 14:36  RIDGELINE WORKPLACE", seed=11)),
        "ridgeline_6": order("ridgeline", "RWI-30394", "2026-12-10", "2027-03-08", "Q-87869", "School board offices", school, furnish(30, 28, r, "S"), ("finish_not_offered",), {15: item("DK-7230", None, "F210")}),
        "ridgeline_7": order("ridgeline", "RWI-30409", "2026-12-11", "2027-03-29", "Q-87899", "Museum offices, level 3", museum, furnish(31, 36, r, "M")),
        "cobalt_3": order("cobalt", "C117-2181", "2026-12-07", "2027-03-29", "Q-87808", "Credit union training room", bank, furnish(32, 14, c, "T"), finish=lambda p: phone(p, folds=(-0.5,), seed=73, desk=(70, 60, 50), turn=-0.5)),
        "cobalt_4": order("cobalt", "C117-2199", "2026-12-11", "2027-04-05", "Q-87911", "School board, floor 1", school, furnish(33, 33, c, "F"), ("discontinued",), {22: item("CH-405", "F330", "E05")}, finish=lambda p: paper(p, {1: [stamp(0.68, 0.03, "REC'D DEC 11", "red", 4)]}, 0.8, seed=74, color=False)),
    }
    ch = {
        "aldercrest_change_1": change("aldercrest", "AC-7702", "1", "2026-12-09", "Wall moved, two desks no longer fit", [{"line_number": 5, "action": "change", "item_number": "DK-6030", "old_quantity": 8, "quantity": 6}, {"line_number": 11, "action": "cancel", "item_number": "PN-4260", "old_quantity": 4, "quantity": 0}], draw=change_slip,
                                      finish=lambda p: phone(p, folds=(0.5,), seed=75, desk=(112, 100, 86))),
        "aldercrest_change_2": change("aldercrest", "AC-7702", "2", "2026-12-14", "Client wants darker wood", [{"line_number": 5, "action": "change", "item_number": "DK-6030", "old_quantity": 6, "quantity": 6, "finish_code": "W31"}], ("old_quantity_differs",), draw=change_slip,
                                      finish=lambda p: phone(p, [ring(0.68, 0.66)], (0.33, 0.66), seed=76, desk=(62, 56, 52), turn=-0.7)),
        "aldercrest_change_3": change("aldercrest", "AC-7688", "1", "2026-12-16", "Lounge comes later", [{"line_number": 3, "action": "change", "item_number": "LG-320", "old_quantity": 3, "quantity": 2}], ("too_late",), draw=change_slip,
                                      finish=lambda p: phone(p, folds=(-0.5,), seed=77, desk=(96, 74, 52), turn=0.5)),
        "fourth_change_1": change("fourth", "4SS-1155", "1", "2026-12-08", "One more meeting room", [{"line_number": 2, "action": "change", "item_number": "CH-220", "old_quantity": 8, "quantity": 14}, {"line_number": 18, "action": "add", "item_number": "TB-36R", "quantity": 1, "finish_code": "W20", "unit_price": 361.92}], draw=change_mail),
        "fourth_change_2": change("fourth", "4SS-1155", "2", "2026-12-11", "Fabric out of the budget", [{"line_number": 6, "action": "change", "item_number": "CH-450", "old_quantity": 10, "quantity": 10, "fabric_code": "F214"}], draw=change_mail),
        "fourth_change_3": change("fourth", "4SS-1171", "1", "2026-12-15", "Fewer people on the floor", [{"line_number": 1, "action": "change", "item_number": "CH-410", "old_quantity": 24, "quantity": 16}, {"line_number": 4, "action": "cancel", "item_number": "SC-2460", "old_quantity": 12, "quantity": 0}], ("line_not_on_order",), draw=change_mail),
        "ridgeline_change_5": change("ridgeline", "RWI-30366", "1", "2026-12-10", "Panels in the client's green", [{"line_number": 12, "action": "change", "item_number": "PN-4860", "old_quantity": 9, "quantity": 9, "fabric_code": "F338"}], finish=lambda p: fax(p, sender="2026-12-10 09:18  RIDGELINE WORKPLACE", seed=12)),
    }
    entered = [("AC-7702", 5, "DK-6030", 8, "entered"), ("AC-7702", 11, "PN-4260", 4, "entered"), ("AC-7688", 3, "LG-320", 3, "in production"), ("4SS-1155", 2, "CH-220", 8, "entered"), ("4SS-1155", 6, "CH-450", 10, "entered"),
               ("4SS-1171", 1, "CH-410", 24, "entered"), ("RWI-30366", 12, "PN-4860", 9, "entered")]
    return docs | ch, entered
