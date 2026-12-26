"""Build the labeled sets of four demos: long_orders, food_orders, travel_retail_orders, invoice_matching.

    python eval/make_poc_sets.py

Every company, person, article, barcode and tax number is invented; the check digits are right unless a mistake was
planted. Each value is written once: the page, its label and the reference tables all come from it. `flags`
says which checks have to speak up, and every other check has to stay silent. busy_week.py adds the second week:
more senders, mails without an attachment, forms filled in by hand, phone pictures, faxes.
"""

from __future__ import annotations

import csv
import io
import random
from pathlib import Path
from typing import Any

import busy_week
import yaml
from make_bol_set import Sheet
from make_packs import Look, join, scan
from reportlab.lib.pagesizes import A4, landscape, letter

HERE = Path(__file__).parent
TEMPLATES = HERE.parent / "src/intakeflow/templates"
HOLD, SENT = "needs_review", "exported"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

Files = dict[str, bytes]


def num(v: float, lang: str = "en", dec: int = 2) -> str:
    s = f"{v:,.{dec}f}"
    return s if lang == "en" else s.translate(str.maketrans(",.", ".,"))


def day(iso: str, style: str) -> str:
    y, m, d = iso.split("-")
    return {"us": f"{m}/{d}/{y}", "eu": f"{d}/{m}/{y}", "de": f"{d}.{m}.{y}", "text": f"{int(d)} {MONTHS[int(m) - 1]} {y}", "iso": iso}[style]


def addr(a: tuple, order: str = "us") -> str:
    """(name, line1, city, state, postal code) as printed."""
    last = f"{a[2]}, {a[3]} {a[4]}" if order == "us" else f"{a[4]} {a[2]}" + (f" ({a[3]})" if a[3] else "")
    return "\n".join(x for x in (a[0], a[1], last) if x.strip()).replace("&", "&amp;")


def spot(prefix: str, a: tuple) -> dict[str, Any]:
    return {f"{prefix}.{k}": v or None for k, v in zip(("name", "line1", "city", "state", "postal_code"), a) if v}


def sort_out(docs: dict[str, tuple[Any, dict]]) -> tuple[Files, list[dict]]:
    """Files by what they are, and one case each. A mail has no file: its text is in the case."""
    files, cases = {}, []
    for k, (d, e) in docs.items():
        case: dict[str, Any] = {"id": k.replace("_", "-")}
        if isinstance(d, busy_week.Mail):
            case |= {"sender": d.sender, "subject": d.subject, "body": d.text}
        else:
            name = k + {b"%P": ".pdf", b"\xff\xd8": ".jpg", b"PK": ".xlsx"}[d[:2]]
            files[name], case["file"] = d, f"docs/{name}"
        cases.append({**case, "expect": e})
    return files, cases


def write(pack: str, files: Files, cases: list[dict], tables: dict[str, list[dict]], every: set[str]) -> None:
    root = HERE / "packs" / pack
    (root / "docs").mkdir(parents=True, exist_ok=True)
    for old in (root / "docs").iterdir():
        if old.name not in files:
            old.unlink()
    for name, data in files.items():
        (root / "docs" / name).write_bytes(data)
    for c in cases:
        for e in c["expect"].get("documents") or [c["expect"]]:
            if e["status"] != "ignored":
                e["flags_exclude"] = sorted(every - set(e.get("flags_include", [])))

    class Plain(yaml.SafeDumper):
        def ignore_aliases(self, data: Any) -> bool:
            return True

    head = f"# Made by eval/make_poc_sets.py: change it there.\n# intakeflow eval -c src/intakeflow/templates/{pack}/config.yaml --cases eval/packs/{pack}/cases.yaml\n"
    (root / "cases.yaml").write_text(head + yaml.dump({"as_of": "2026-12-18", "cases": cases}, Dumper=Plain, sort_keys=False, width=200, allow_unicode=True, default_flow_style=None), encoding="utf-8")
    for name, rows in tables.items():
        with open(TEMPLATES / pack / "reference" / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    print(pack, len(cases), "cases")


def rules_of(pack: str) -> set[str]:
    """Every code that can hold a document of this pack, except those that only say how sure the model was."""
    cfg = yaml.safe_load((TEMPLATES / pack / "config.yaml").read_text(encoding="utf-8"))
    found = {f"{m['name']}_{end}" for m in cfg["reference"]["matchers"] for end in ("not_found", "uncertain", "missing", "lookup_failed")}
    return {r["id"] for r in cfg["rules"]} | found


# ================================================================== long_orders

DEALERS = {
    "ridgeline": ("D-2041", "Ridgeline Workplace Interiors", ("Ridgeline Workplace Interiors", "88 Front St W", "Toronto", "ON", "M5J 1E6"), 48),
    "cobalt": ("D-2077", "Cobalt Office Group Inc", ("Cobalt Office Group Inc", "2150 Meadowvale Blvd", "Mississauga", "ON", "L5N 6R2"), 45),
    "aldercrest": ("D-2093", "Aldercrest Interiors Ltd", ("Aldercrest Interiors Ltd", "410 Wellington St", "Ottawa", "ON", "K2P 1B4"), 46),
    "fourth": ("D-2110", "Fourth Street Studio", ("Fourth Street Studio", "17 Fourth St E", "Calgary", "AB", "T2G 2T6"), 42),
}
FABRICS = ["F210", "F214", "F330", "F338", "F402"]
PLAINS = ["E01", "E05", "E12"]
WOODS = ["W20", "W24", "W31"]
MODELS = [  # model, description, list price, fabrics, finishes, status
    ("CH-410", "Task chair, mid back, adjustable arms", 689.0, FABRICS, PLAINS, "active"), ("CH-450", "Task chair, high back, headrest", 842.0, FABRICS, PLAINS, "active"),
    ("CH-220", "Guest chair, sled base", 412.0, FABRICS[:4], PLAINS, "active"), ("CH-120", "Stacking chair, poly shell", 198.0, [], PLAINS, "active"),
    ("LG-300", "Lounge chair, single seat", 1265.0, FABRICS, WOODS, "active"), ("LG-320", "Lounge sofa, two seat", 2140.0, FABRICS, WOODS, "active"),
    ("DK-6030", "Height adjustable desk 60 x 30", 1184.0, [], WOODS + PLAINS, "active"), ("DK-7230", "Height adjustable desk 72 x 30", 1296.0, [], WOODS + PLAINS, "active"),
    ("TB-4896", "Conference table 48 x 96, boat shape", 2380.0, [], WOODS, "active"), ("TB-36R", "Round table 36, pedestal base", 624.0, [], WOODS + PLAINS, "active"),
    ("ST-1530", "Mobile pedestal, box/file", 356.0, [], PLAINS, "active"), ("ST-3650", "Lateral file 36 wide, 4 drawer", 1048.0, [], PLAINS, "active"),
    ("PN-4260", "Panel 42 x 60, tackable", 388.0, FABRICS, PLAINS, "active"), ("PN-4860", "Panel 48 x 60, tackable", 421.0, FABRICS, PLAINS, "active"),
    ("SC-2460", "Desk screen 24 x 60", 246.0, FABRICS[:3], [], "active"), ("CH-405", "Task chair, former model", 655.0, FABRICS, PLAINS, "discontinued"),
]
MODEL = {m[0]: m for m in MODELS}


def furnish(seed: int, n: int, discount: float, rooms: str) -> list[dict[str, Any]]:
    """An order as a dealer specifies it: rooms with a few models each, always the same choice for the same seed."""
    rng = random.Random(seed)
    active = [m for m in MODELS if m[5] == "active"]
    out = []
    for i in range(1, n + 1):
        m = active[rng.randrange(len(active))]
        out.append({"line_number": i, "item_number": m[0], "description": m[1], "fabric_code": rng.choice(m[3]) if m[3] else None, "finish_code": rng.choice(m[4]) if m[4] else None,
                    "tag": f"{rooms}{100 + 10 * ((i - 1) // 4) + rng.randrange(1, 9)}", "quantity": rng.choice([1, 2, 2, 4, 6, 8, 12, 16]), "list_price": m[2], "discount_pct": discount})
    return out


def long_order(dealer: str, no: str, date: str, want: str, quote: str, project: str, to: tuple, lines: list[dict], flags: tuple = (), fix: dict | None = None, scanned: float | None = None, draw: Any = None, finish: Any = None) -> tuple[Any, dict]:
    for i, change in (fix or {}).items():
        lines[i - 1].update(change)
    for ln in lines:
        ln.setdefault("unit_price", round(ln["list_price"] * (1 - ln["discount_pct"] / 100) + 1e-9, 2))
        ln["extended_price"] = round(ln["unit_price"] * ln["quantity"], 2)
    total = round(sum(ln["extended_price"] for ln in lines), 2)
    _, name, home, _ = DEALERS[dealer]
    if draw:
        pdf = draw({"no": no, "date": date, "want": want, "quote": quote, "project": project, "to": to, "name": name, "home": home, "lines": lines, "total": total, "day": lambda d: day(d, "text")})
    elif dealer == "ridgeline":
        L = Look(size=8, accent="#234e52")
        rows = [[ln["line_number"], f"<b>{ln['item_number']}</b>\n{ln['description']}\n" + " / ".join(x for x in (f"Fabric: {ln['fabric_code']}" if ln["fabric_code"] else "", f"Finish: {ln['finish_code']}" if ln["finish_code"] else "") if x),
                 ln["tag"], ln["quantity"], num(ln["list_price"]), f"{ln['discount_pct']:g}", num(ln["unit_price"]), num(ln["extended_price"])] for ln in lines]
        pdf = L.pdf(L.side(f"<b><font size=14>{name}</font></b>\n{addr(home).split(chr(10), 1)[1]}", f"<b><font size=13>PURCHASE ORDER {no}</font></b>\nDate {day(date, 'us')}\nYour quote {quote}\nDeliver {day(want, 'us')}"), 0,
                    L.side("Vendor\nExample Office Furniture\n1 Assembly Rd\nToronto, ON M9W 5L1", f"Ship to\n{addr(to)}", f"Project\n{project}"), 0,
                    L.table(["Ln", "Product", "Tag", "Qty", "List", "Disc %", "Net", "Extended"], rows, [24, 226, 48, 32, 56, 38, 56, 64]), 0,
                    L.text(f"Total of goods, before tax   CAD {num(total)}", "b"), 0, L.text("Tag every carton with the room mark above. Call the site 24 hours before delivery.", "small"))
    else:
        L = Look("Courier", 7.5, "#000000", grid=False, page=landscape(letter))
        rows = [[f"{ln['line_number']:03d}", ln["item_number"], ln["description"].upper(), ln["fabric_code"] or "", ln["finish_code"] or "", ln["tag"], ln["quantity"], num(ln["list_price"]), f"{ln['discount_pct']:.1f}", num(ln["unit_price"]), num(ln["extended_price"])] for ln in lines]
        pdf = L.pdf(L.text(name.upper(), "h"), L.text(f"P.O. {no}   DATE {day(date, 'text').upper()}   REQUIRED {day(want, 'text').upper()}   QUOTE {quote}"), 0,
                    L.side(f"SHIP TO\n{addr(to).upper()}", f"JOB\n{project.upper()}", "TO\nEXAMPLE OFFICE FURNITURE"), 0,
                    L.table(["LINE", "MODEL", "DESCRIPTION", "FAB", "FIN", "MARK", "QTY", "LIST", "DISC", "NET", "AMOUNT"], rows, [34, 58, 236, 38, 38, 50, 34, 60, 38, 60, 74]), 0, L.text(f"ORDER TOTAL CAD {num(total)}", "b"))
    if scanned is not None:
        pdf = scan(pdf, scanned)
    if finish:
        pdf = finish(pdf)
    exp = {"document_type": "purchase_order", "status": HOLD if flags else SENT,
           "fields": {"header.po_number": no, "header.po_date": date, "header.quote_number": quote, "header.requested_delivery_date": want, "resolved.customer_id": DEALERS[dealer][0], **spot("header.ship_to", to), "header.order_total": total},
           "lines": [{k: ln[k] for k in ("line_number", "item_number", "fabric_code", "finish_code", "tag", "quantity", "list_price", "discount_pct", "unit_price", "extended_price")} for ln in lines]}
    if flags:
        exp["flags_include"] = list(flags)
    return pdf, exp


def change_order(dealer: str, po: str, n: str, date: str, reason: str, rows: list[dict], flags: tuple = (), scanned: float | None = None, draw: Any = None, finish: Any = None) -> tuple[Any, dict]:
    name, home = DEALERS[dealer][1], DEALERS[dealer][2]
    keys = ("line_number", "action", "item_number", "old_quantity", "quantity", "fabric_code", "finish_code", "unit_price", "delivery_date")
    rows = [{k: r.get(k) for k in keys} for r in rows]

    def asks(r: dict) -> str:
        parts = [f"fabric {r['fabric_code']}" if r["fabric_code"] else "", f"finish {r['finish_code']}" if r["finish_code"] else "", f"net price {num(r['unit_price'])}" if r["unit_price"] else "",
                 f"deliver {day(r['delivery_date'], 'us')}" if r["delivery_date"] else ""]
        what = ", ".join(p for p in parts if p)
        return {"cancel": "Cancel this line", "add": f"New line: {what}", "change": f"Change to {what}" if what else "Quantity change"}[r["action"]]

    if draw:
        pdf = draw({"po": po, "n": n, "date": date, "reason": reason, "rows": rows, "day": lambda d: day(d, "text")})
    elif dealer == "ridgeline":
        L = Look(size=9, accent="#234e52")
        pdf = L.pdf(L.side(f"<b><font size=14>{name}</font></b>\n{addr(home).split(chr(10), 1)[1]}", f"<b><font size=13>CHANGE ORDER {n}</font></b>\nto purchase order {po}\nDate {day(date, 'us')}"), 0,
                    L.text(f"Reason: {reason}"), 0, L.table(["Order line", "Product", "Was", "Now", "Change"], [[r["line_number"], r["item_number"], "-" if r["old_quantity"] is None else r["old_quantity"], r["quantity"], asks(r)] for r in rows], [58, 80, 44, 44, 300]), 0,
                    L.text("All other lines stay as ordered. Please confirm in writing."))
    else:
        L = Look("Courier", 9, "#000000", grid=False)
        body = [L.text(f"LINE {r['line_number']:03d}  {r['item_number']}  QTY WAS {'NONE' if r['old_quantity'] is None else r['old_quantity']} NOW {r['quantity']}.  {asks(r).upper()}.") for r in rows]
        pdf = L.pdf(L.text(name.upper(), "h"), L.text(f"REVISION {n} TO P.O. {po}      {day(date, 'text').upper()}", "b"), 0, L.text(f"REASON: {reason.upper()}"), 0, *[x for b in body for x in (b, 0)], L.text("NO OTHER CHANGES. ACKNOWLEDGE BY RETURN."))
    if scanned is not None:
        pdf = scan(pdf, scanned)
    if finish:
        pdf = finish(pdf)
    exp = {"document_type": "order_change", "status": HOLD if flags else SENT, "fields": {"header.po_number": po, "header.change_number": n, "header.change_date": date, "resolved.customer_id": DEALERS[dealer][0]}, "lines": rows}
    if flags:
        exp["flags_include"] = list(flags)
    return pdf, exp


def long_orders() -> None:
    law, clinic, campus = ("Harbour Law LLP", "200 Bay St Fl 31", "Toronto", "ON", "M5J 2J5"), ("Lakeview Family Clinic", "1440 Lakeshore Rd E", "Mississauga", "ON", "L5E 1G4"), ("Northgate College", "75 Campus Way", "Barrie", "ON", "L4M 3X9")
    r, c = 48, 45
    first, second = furnish(11, 31, r, "R"), furnish(12, 34, r, "R")
    docs = {
        "ridgeline_1": long_order("ridgeline", "RWI-30417", "2026-12-14", "2027-03-08", "Q-88120", "Harbour Law, floor 31", law, first),
        "ridgeline_2": long_order("ridgeline", "RWI-30422", "2026-12-15", "2027-03-22", "Q-88134", "Harbour Law, floor 32", law, second,
                                  ("fabric_not_offered", "finish_missing"), {17: {"item_number": "CH-220", "description": MODEL["CH-220"][1], "list_price": 412.0, "fabric_code": "F402", "finish_code": "E05"},
                                                                             26: {"item_number": "DK-6030", "description": MODEL["DK-6030"][1], "list_price": 1184.0, "fabric_code": None, "finish_code": None}}),
        "ridgeline_3": long_order("ridgeline", "RWI-30431", "2026-12-16", "2027-02-26", "Q-88151", "Lakeview clinic refresh", clinic, furnish(13, 12, r, "C")),
        "ridgeline_4": long_order("ridgeline", "RWI-30436", "2026-12-17", "2027-03-15", "Q-88160", "Lakeview clinic, phase 2", clinic, furnish(14, 22, r, "C"), ("list_price_old",),
                                  {9: {"item_number": "CH-410", "description": MODEL["CH-410"][1], "list_price": 659.0, "fabric_code": "F330", "finish_code": "E01"}}),
        "cobalt_1": long_order("cobalt", "C117-2208", "2026-12-14", "2027-04-05", "Q-87990", "Northgate College library", campus, furnish(15, 30, c, "L"), scanned=0.5),
        "cobalt_2": long_order("cobalt", "C117-2215", "2026-12-16", "2027-04-12", "Q-88012", "Northgate College staff wing", campus, furnish(16, 18, c, "S"), ("discontinued", "discount_differs"),
                               {5: {"item_number": "CH-405", "description": MODEL["CH-405"][1], "list_price": 655.0, "fabric_code": "F214", "finish_code": "E12"}, 11: {"discount_pct": 50.0}}, scanned=-0.7),
        "ridgeline_change_1": change_order("ridgeline", "RWI-30388", "1", "2026-12-15", "Two offices became one meeting room", [
            {"line_number": 4, "action": "change", "item_number": "CH-410", "old_quantity": 12, "quantity": 8}, {"line_number": 7, "action": "cancel", "item_number": "DK-6030", "old_quantity": 2, "quantity": 0},
            {"line_number": 21, "action": "add", "item_number": "TB-4896", "quantity": 1, "finish_code": "W24", "unit_price": 1237.60}]),
        "ridgeline_change_2": change_order("ridgeline", "RWI-30351", "3", "2026-12-16", "Client changed the lounge fabric", [
            {"line_number": 2, "action": "change", "item_number": "LG-300", "old_quantity": 4, "quantity": 4, "fabric_code": "F338"}, {"line_number": 3, "action": "change", "item_number": "LG-320", "old_quantity": 2, "quantity": 2, "fabric_code": "F338"}], ("too_late",)),
        "ridgeline_change_3": change_order("ridgeline", "RWI-30388", "2", "2026-12-17", "Extra guest seating", [
            {"line_number": 9, "action": "change", "item_number": "CH-220", "old_quantity": 4, "quantity": 10}], ("old_quantity_differs",)),
        "ridgeline_change_4": change_order("ridgeline", "RWI-30402", "1", "2026-12-17", "Site not ready", [
            {"line_number": 1, "action": "change", "item_number": "DK-7230", "old_quantity": 16, "quantity": 16, "delivery_date": "2027-04-19"}, {"line_number": 2, "action": "change", "item_number": "ST-1530", "old_quantity": 16, "quantity": 16, "delivery_date": "2027-04-19"}]),
        "cobalt_change_1": change_order("cobalt", "C117-2190", "1", "2026-12-15", "Finish out of step with the millwork", [
            {"line_number": 1, "action": "change", "item_number": "TB-36R", "old_quantity": 6, "quantity": 6, "finish_code": "W31"}, {"line_number": 6, "action": "cancel", "item_number": "ST-3650", "old_quantity": 3, "quantity": 0}], ("line_not_on_order",), scanned=0.8),
        "cobalt_change_2": change_order("cobalt", "C117-2190", "2", "2026-12-17", "More screens", [
            {"line_number": 3, "action": "change", "item_number": "SC-2460", "old_quantity": 10, "quantity": 14}], scanned=-1.1),
    }
    entered = [("RWI-30388", 4, "CH-410", 12, "entered"), ("RWI-30388", 7, "DK-6030", 2, "entered"), ("RWI-30388", 9, "CH-220", 6, "entered"), ("RWI-30351", 2, "LG-300", 4, "in production"), ("RWI-30351", 3, "LG-320", 2, "entered"),
               ("RWI-30402", 1, "DK-7230", 16, "entered"), ("RWI-30402", 2, "ST-1530", 16, "entered"), ("C117-2190", 1, "TB-36R", 6, "entered"), ("C117-2190", 3, "SC-2460", 10, "entered"), ("C117-2190", 5, "ST-3650", 3, "entered")]
    more, lines = busy_week.long(long_order, change_order, furnish, MODEL)
    entered += lines
    write("long_orders", *sort_out(docs | more), {
        "customers": [{"customer_id": i, "name": n, "alias_names": n.split()[0], "discount_pct": d} for i, n, _, d in DEALERS.values()],
        "items": [{"item_number": m[0], "description": m[1], "list_price": f"{m[2]:.2f}", "fabrics": "|".join(m[3]), "finishes": "|".join(m[4]), "status": m[5]} for m in MODELS],
        "order_lines": [dict(zip(("po_number", "line_number", "item_number", "quantity", "stage"), e)) for e in entered]}, rules_of("long_orders"))


# ================================================================== food_orders


def ean13(base: str) -> str:
    total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(base))
    return base + str((10 - total % 10) % 10)


def luhn11(base: str) -> str:
    total = sum(sum(divmod(int(c) * (2 if i % 2 else 1), 10)) for i, c in enumerate(base))
    return base + str((10 - total % 10) % 10)


def cif(letter_: str, digits: str) -> str:
    odd = sum(sum(divmod(int(c) * 2, 10)) for c in digits[::2])
    return f"{letter_}{digits}{(10 - (odd + sum(int(c) for c in digits[1::2])) % 10) % 10}"


OILS = [  # reference, Spanish, Italian, English, bottles in a case, cases on a layer, price of a bottle
    ("AO-EV-250", "Aceite de oliva virgen extra 250 ml", "Olio extra vergine di oliva 250 ml", "Extra virgin olive oil 250 ml", 12, 20, 2.95),
    ("AO-EV-500", "Aceite de oliva virgen extra 500 ml", "Olio extra vergine di oliva 500 ml", "Extra virgin olive oil 500 ml", 12, 15, 4.90),
    ("AO-EV-1L", "Aceite de oliva virgen extra 1 L", "Olio extra vergine di oliva 1 L", "Extra virgin olive oil 1 L", 12, 10, 8.75),
    ("AO-SU-1L", "Aceite de oliva suave 1 L", "Olio di oliva delicato 1 L", "Mild olive oil 1 L", 12, 10, 7.10),
    ("AO-SU-5L", "Aceite de oliva suave garrafa 5 L", "Olio di oliva delicato tanica 5 L", "Mild olive oil 5 L can", 3, 8, 33.40),
    ("AO-BI-500", "Aceite virgen extra ecológico 500 ml", "Olio extra vergine biologico 500 ml", "Organic extra virgin olive oil 500 ml", 6, 24, 6.60),
    ("AO-SP-200", "Aceite de oliva en spray 200 ml", "Olio di oliva spray 200 ml", "Olive oil spray 200 ml", 12, 18, 2.60),
    ("VI-JE-250", "Vinagre de Jerez 250 ml", "Aceto di Jerez 250 ml", "Sherry vinegar 250 ml", 12, 20, 2.15),
    ("AO-EV-750", "Aceite de oliva virgen extra 750 ml", "Olio extra vergine di oliva 750 ml", "Extra virgin olive oil 750 ml", 12, 11, 6.95),
    ("AO-EV-3L", "Aceite de oliva virgen extra garrafa 3 L", "Olio extra vergine di oliva tanica 3 L", "Extra virgin olive oil 3 L can", 4, 9, 24.80),
    ("AO-EV-5L", "Aceite de oliva virgen extra garrafa 5 L", "Olio extra vergine di oliva tanica 5 L", "Extra virgin olive oil 5 L can", 3, 8, 40.10),
    ("AO-PI-500", "Aceite virgen extra Picual 500 ml", "Olio extra vergine Picual 500 ml", "Extra virgin olive oil Picual 500 ml", 12, 15, 5.60),
    ("AO-AR-500", "Aceite virgen extra Arbequina 500 ml", "Olio extra vergine Arbequina 500 ml", "Extra virgin olive oil Arbequina 500 ml", 12, 15, 5.75),
    ("AO-HO-500", "Aceite virgen extra Hojiblanca 500 ml", "Olio extra vergine Hojiblanca 500 ml", "Extra virgin olive oil Hojiblanca 500 ml", 12, 15, 5.55),
    ("AO-IN-1L", "Aceite de oliva intenso 1 L", "Olio di oliva intenso 1 L", "Intense olive oil 1 L", 12, 10, 7.35),
    ("AO-BI-250", "Aceite virgen extra ecológico 250 ml", "Olio extra vergine biologico 250 ml", "Organic extra virgin olive oil 250 ml", 6, 28, 3.90),
    ("AO-AJ-250", "Aceite de oliva con ajo 250 ml", "Olio di oliva all'aglio 250 ml", "Garlic olive oil 250 ml", 6, 28, 3.45),
    ("AO-GU-250", "Aceite de oliva con guindilla 250 ml", "Olio di oliva al peperoncino 250 ml", "Chilli olive oil 250 ml", 6, 28, 3.45),
    ("AG-GI-1L", "Aceite de girasol alto oleico 1 L", "Olio di girasole alto oleico 1 L", "High oleic sunflower oil 1 L", 15, 10, 2.35),
    ("AG-GI-5L", "Aceite de girasol alto oleico 5 L", "Olio di girasole alto oleico 5 L", "High oleic sunflower oil 5 L", 3, 8, 11.20),
    ("VI-VB-500", "Vinagre de vino blanco 500 ml", "Aceto di vino bianco 500 ml", "White wine vinegar 500 ml", 12, 15, 1.25),
    ("VI-VT-500", "Vinagre de vino tinto 500 ml", "Aceto di vino rosso 500 ml", "Red wine vinegar 500 ml", 12, 15, 1.25),
    ("VI-MZ-500", "Vinagre de manzana 500 ml", "Aceto di mele 500 ml", "Cider vinegar 500 ml", 12, 15, 1.40),
    ("VI-MO-250", "Vinagre balsámico de Módena 250 ml", "Aceto balsamico di Modena 250 ml", "Balsamic vinegar of Modena 250 ml", 12, 20, 2.85),
]
OIL = {o[0]: o for o in OILS}
OIL_EAN = {o[0]: ean13(f"84100990{i:04d}") for i, o in enumerate(OILS, 101)}
SHOPS = {  # id, name, alias, tax number, ship-to id, address, line discount, prices per case?
    "sol": ("0001000412", "Supermercados Sol del Sur S.A.", "Sol del Sur", cif("A", "4190337"), "0001000413", ("Plataforma Logística Dos Hermanas", "Calle Torre de los Herberos 14", "Dos Hermanas", "Sevilla", "41703"), 8, True),
    "norte": ("0001000587", "Distribuciones Norte Alimentación S.L.", "Dinoral", cif("B", "4872210"), "0001000587", ("Distribuciones Norte Alimentación S.L.", "Polígono Ugaldeguren 22", "Zamudio", "Bizkaia", "48170"), 5, True),
    "lago": ("0002000031", "Mercati del Lago S.p.A.", "Mercati del Lago", "IT" + luhn11("0318845016"), "0002000032", ("Centro Distribuzione Mercati del Lago", "Via dell'Artigianato 47", "Rovato", "BS", "25038"), 10, False),
    "borgo": ("0002000058", "Ingrosso Alimentari Borgo S.r.l.", "Borgo Ingrosso", "IT" + luhn11("0274419035"), "0002000058", ("Ingrosso Alimentari Borgo S.r.l.", "Via Emilia Ovest 212", "Parma", "PR", "43126"), 4, False),
    "fen": ("0003000019", "Fenland Fine Foods Ltd", "Fenland Foods", "GB 000 5541 72", "0003000019", ("Fenland Fine Foods Ltd", "Unit 6 Sluice Road", "Ely", "", "CB7 4EX"), 6, True),
    "olmedo": ("0001000641", "Casa Olmedo Hostelería S.L.", "Casa Olmedo", cif("B", "2355108"), "0001000641", ("Casa Olmedo Hostelería S.L.", "Mercado de Abastos 3", "Linares", "Jaén", "23700"), 3, True),
    "levante": ("0001000703", "Hipermercados Levante S.A.", "Hiper Levante", cif("A", "4612904"), "0001000704", ("Plataforma Ribarroja", "Polígono El Oliveral, Calle V 8", "Riba-roja de Túria", "Valencia", "46394"), 11, True),
    "vento": ("0002000077", "Gastronomia Vento S.r.l.", "Gastronomia Vento", "IT" + luhn11("0215577301"), "0002000077", ("Gastronomia Vento S.r.l.", "Via San Felice 88", "Bologna", "BO", "40122"), 0, False),
    "harrow": ("0003000026", "Harrow & Finch Delicatessen Ltd", "Harrow and Finch", "GB 000 6129 05", "0003000026", ("Harrow & Finch Delicatessen Ltd", "19 Pump Street", "Bath", "", "BA1 1LZ"), 5, True),
}
UNITS = {"es": ("cajas", "botellas"), "it": ("cartoni", "bottiglie"), "en": ("cases", "bottles")}


def oil(ref: str, qty: int, unit: str = "CT", price: float | None = None, disc: float | None = None, ean: str | None = None) -> dict[str, Any]:
    return {"ref": ref, "qty": qty, "unit": unit, "price": price, "disc": disc, "ean": ean or OIL_EAN[ref]}


def food_order(shop: str, no: str, date: str, want: str, lines: list[dict], flags: tuple = (), promo: str | None = None, tax: str | None = None, status: str | None = None, scanned: float | None = None, note: str = "", draw: Any = None, finish: Any = None, priced: bool = True) -> tuple[Any, dict]:
    sid, name, _, tax_id, ship_id, to, disc, _ = SHOPS[shop]
    lang = {"000100": "es", "000200": "it", "000300": "en"}[sid[:6]]
    tax = tax or tax_id
    rows, total = [], 0.0
    for ln in lines:
        o = OIL[ln["ref"]]
        price = ln["price"] or round(o[6] * (o[4] if ln["unit"] == "CT" else 1), 2)
        d = disc if ln["disc"] is None else ln["disc"]
        amount = round(ln["qty"] * price * (1 - d / 100) + 1e-9, 2)
        total += amount
        rows.append({**ln, "price": price, "disc": d, "amount": amount, "name": o[{"es": 1, "it": 2, "en": 3}[lang]], "uom": UNITS[lang][ln["unit"] != "CT"]})
    total, n = round(total, 2), lambda v, dec=2: num(v, lang, dec)
    if draw:
        pdf = draw({"no": no, "date": date, "want": want, "tax": tax, "to": to, "name": name, "rows": rows, "total": total, "n": n, "day": lambda d: day(d, "eu")})
    elif shop == "sol":
        L = Look(size=8.5, accent="#b3400e", page=A4)
        pdf = L.pdf(L.side(f"<b><font size=14>{name}</font></b>\nAvda. de la Innovación 9, 41020 Sevilla\nCIF {tax}", f"<b><font size=13>PEDIDO DE COMPRA</font></b>\nNº {no}\nFecha {day(date, 'eu')}\nEntrega {day(want, 'eu')}"), 0,
                    L.side("Proveedor\nExample Olive Oil Company\nCarretera de Córdoba km 4, Jaén", f"Lugar de entrega\n{addr(to, 'eu')}", f"Promoción\n{promo or '-'}", box=True), 0,
                    L.table(["EAN", "Su ref.", "Descripción", "Cantidad", "Unidad", "Precio", "Dto. %", "Importe"], [[r["ean"], r["ref"], r["name"], n(r["qty"], 0), r["uom"], n(r["price"]), n(r["disc"], 1), n(r["amount"])] for r in rows], [78, 56, 142, 54, 46, 46, 38, 63]), 0,
                    L.text(f"<b>Total sin IVA: {n(total)} EUR</b>"), 0, L.text(note or "Entrega con cita previa. Rogamos confirmen el pedido en 24 horas.", "small"))
    elif shop == "norte":
        L = Look("Courier", 9, "#000000", grid=False, page=A4)
        pdf = L.pdf(L.text("DISTRIBUCIONES NORTE ALIMENTACION S.L.", "h"), L.text(f"NIF {tax}   Poligono Ugaldeguren 22, 48170 Zamudio"), 0, L.text(f"PEDIDO {no}    FECHA {day(date, 'eu')}    ENTREGA {day(want, 'eu')}", "b"),
                    L.text(f"ENTREGAR EN: {', '.join(x for x in to[1:3])} {to[4]} ({to[3]})"), *([L.text(f"CAMPANA: {promo}")] if promo else []), 0,
                    L.table(["CODIGO EAN", "ARTICULO", "CANT", "UD", "PRECIO", "DTO", "IMPORTE"], [[r["ean"], r["name"], n(r["qty"], 0), r["uom"], n(r["price"]), n(r["disc"], 0), n(r["amount"])] for r in rows], [88, 176, 44, 58, 50, 34, 72]), 0,
                    L.text(f"TOTAL EUR {n(total)}", "b"))
    elif shop == "lago":
        L = Look(size=8.5, accent="#0a5c3e", page=A4, grid=False)
        pdf = L.pdf(L.text("Mercati del Lago S.p.A.", "h"), L.text(f"Via Garibaldi 3, 25100 Brescia - P. IVA {tax}"), 0, L.side(f"<b>Ordine d'acquisto {no}</b>\ndel {day(date, 'eu')}\nConsegna richiesta {day(want, 'eu')}", f"Destinazione merce\n{addr(to, 'eu')}", f"Fornitore\nExample Olive Oil Company\nCodice promozione: {promo or 'nessuno'}"), 0,
                    L.table(["Cod. EAN", "Vs. codice", "Descrizione", "Q.tà", "U.M.", "Prezzo", "Sconto %", "Importo"], [[r["ean"], r["ref"], r["name"], n(r["qty"], 0), r["uom"], n(r["price"]), n(r["disc"], 1), n(r["amount"])] for r in rows], [78, 60, 150, 44, 48, 42, 42, 60]), 0,
                    L.side("", f"<b>Totale imponibile EUR {n(total)}</b>"), 0, L.text("Merce franco destino. Indicare il numero d'ordine sul DDT.", "small"))
    elif shop == "borgo":
        L = Look("Times-Roman", 10, "#5a1f1f", page=A4)
        pdf = L.pdf(L.text("INGROSSO ALIMENTARI BORGO S.r.l.", "h"), L.text(f"Via Emilia Ovest 212, 43126 Parma (PR)   Partita IVA {tax}"), 0, L.text(f"Ordine n. <b>{no}</b> del {day(date, 'eu')}, da consegnare entro il {day(want, 'eu')} al nostro magazzino di Via Emilia Ovest 212, 43126 Parma (PR)."), 0,
                    L.table(["EAN", "Articolo", "Quantità", "Prezzo unitario", "Sc.", "Totale"], [[r["ean"], r["name"], f"{n(r['qty'], 0)} {r['uom']}", n(r["price"]), f"{n(r['disc'], 0)}%", n(r["amount"])] for r in rows], [84, 176, 82, 62, 36, 72]), 0, L.text(f"Totale ordine euro {n(total)} + IVA", "b"))
    else:
        L = Look(size=9.5, accent="#27406b", page=A4)
        pdf = L.pdf(L.side(f"<b><font size=15>{name}</font></b>\nUnit 6 Sluice Road, Ely CB7 4EX\nVAT {tax}", f"<b>Purchase order {no}</b>\n{day(date, 'text')}\nDeliver by {day(want, 'text')}"), 0, L.side("Supplier: Example Olive Oil Company", f"Deliver to\n{to[0]}\n{to[1]}\n{to[2]} {to[4]}"), 0,
                    L.table(["Your code", "Barcode", "Product", "Qty", "Unit", "Price EUR", "Disc", "Amount"], [[r["ref"], r["ean"], r["name"], n(r["qty"], 0), r["uom"], n(r["price"]), f"{r['disc']:g}%", n(r["amount"])] for r in rows], [62, 86, 140, 34, 44, 52, 38, 66]), 0, L.text(f"Order total EUR {n(total)}", "b"))
    if scanned is not None:
        pdf = scan(pdf, scanned)
    if finish:
        pdf = finish(pdf)
    f = {"header.po_number": no, "header.po_date": date, "header.requested_delivery_date": want, "header.tax_id": tax, "header.promotion": promo, "resolved.customer_id": sid, "resolved.ship_to_id": ship_id,
         "header.ship_to.line1": to[1], "header.ship_to.city": to[2], "header.ship_to.postal_code": to[4], "header.order_total": total}
    if not priced:  # nothing about money on the page, and no barcode either
        f["header.order_total"] = None
        rows = [{**r, "ean": None, "price": None, "disc": None, "amount": None} for r in rows]
    exp = {"document_type": "purchase_order", "status": status or (HOLD if flags else SENT), "fields": f,
           "lines": [{"ean": r["ean"], "resolved.item_number": r["ref"], "quantity": r["qty"], "uom": r["uom"], "resolved.uom_code": r["unit"], "unit_price": r["price"], "discount_pct": r["disc"], "amount": r["amount"]} for r in rows]}
    if flags:
        exp["flags_include"] = list(flags)
    return pdf, exp


def food_orders() -> None:
    typo = OIL_EAN["AO-EV-1L"][:7] + "1" + OIL_EAN["AO-EV-1L"][8:]
    wrong_tax = SHOPS["borgo"][3][:-3] + SHOPS["borgo"][3][-2] + SHOPS["borgo"][3][-3] + SHOPS["borgo"][3][-1]
    docs = {
        "sol_1": food_order("sol", "4500118203", "2026-12-14", "2026-12-21", [oil("AO-EV-500", 60), oil("AO-EV-1L", 1200), oil("AO-SU-1L", 80), oil("AO-SU-5L", 48), oil("VI-JE-250", 40)]),
        "sol_2": food_order("sol", "4500118261", "2026-12-15", "2026-12-22", [oil("AO-EV-250", 40, disc=12), oil("AO-EV-1L", 150), oil("AO-BI-500", 48)], ("discount_too_high",)),
        "sol_3": food_order("sol", "4500118307", "2026-12-16", "2026-12-23", [oil("AO-EV-1L", 200), oil("AO-SP-200", 36)], ("promotion_over",), promo="OTOÑO26"),
        "sol_4": food_order("sol", "4500118344", "2026-12-17", "2026-12-28", [oil("AO-EV-250", 60), oil("AO-EV-500", 45), oil("AO-EV-1L", 90, price=102.90), oil("AO-SU-1L", 100), oil("AO-SU-5L", 16), oil("AO-SP-200", 54), oil("VI-JE-250", 20)], ("price_differs",)),
        "norte_1": food_order("norte", "26/0988", "2026-12-14", "2026-12-22", [oil("AO-EV-1L", 60), oil("AO-SU-5L", 40)], scanned=0.8),
        "norte_2": food_order("norte", "26/0991", "2026-12-15", "2026-12-23", [oil("AO-EV-500", 45), oil("AO-SU-1L", 24), oil("VI-JE-250", 20)], ("not_full_layers",), scanned=-1.0, status=SENT),
        "norte_3": food_order("norte", "26/0997", "2026-12-16", "2026-12-28", [oil("AO-EV-1L", 40, ean=typo), oil("AO-SP-200", 18)], ("barcode_wrong",), scanned=1.3),
        "norte_4": food_order("norte", "26/1002", "2026-12-17", "2026-12-29", [oil("AO-EV-250", 1240), oil("AO-EV-500", 30), oil("AO-BI-500", 24)], promo="NAVIDAD26", scanned=-0.5),
        "lago_1": food_order("lago", "OA-2026-7714", "2026-12-14", "2026-12-23", [oil("AO-EV-500", 720, "UD"), oil("AO-EV-1L", 1440, "UD"), oil("AO-BI-500", 288, "UD")]),
        "lago_2": food_order("lago", "OA-2026-7731", "2026-12-15", "2026-12-24", [oil("AO-EV-1L", 1200, "UD"), oil("AO-SU-1L", 50, "CT", price=7.10)], ("uom_lookup_failed",), status=SENT),
        "lago_3": food_order("lago", "OA-2026-7755", "2026-12-16", "2026-12-28", [oil("AO-EV-250", 960, "UD"), oil("AO-EV-500", 360, "UD", price=4.60), oil("AO-SP-200", 432, "UD")], ("price_differs",)),
        "lago_4": food_order("lago", "OA-2026-7768", "2026-12-17", "2026-12-30", [oil("AO-EV-250", 480, "UD"), oil("AO-EV-500", 1080, "UD"), oil("AO-EV-1L", 2400, "UD"), oil("AO-SU-1L", 600, "UD"), oil("VI-JE-250", 240, "UD")], promo="NAVIDAD26"),
        "borgo_1": food_order("borgo", "1187", "2026-12-15", "2026-12-29", [oil("AO-SU-5L", 72, "UD"), oil("AO-EV-1L", 240, "UD")], scanned=1.1),
        "borgo_2": food_order("borgo", "1192", "2026-12-17", "2026-12-30", [oil("AO-EV-500", 180, "UD"), oil("VI-JE-250", 120, "UD")], ("tax_number_wrong",), tax=wrong_tax, scanned=-0.9),
        "fenland_1": food_order("fen", "FFF-20418", "2026-12-14", "2027-01-06", [oil("AO-EV-500", 30), oil("AO-BI-500", 24), oil("AO-SP-200", 18)]),
        "fenland_2": food_order("fen", "FFF-20431", "2026-12-17", "2027-01-08", [oil("AO-EV-1L", 1050, price=105.0), oil("VI-JE-250", 20, disc=10)], ("discount_too_high",)),
    }
    write("food_orders", *sort_out(docs | busy_week.food(food_order, oil, OIL, SHOPS, OIL_EAN)), {
        "customers": [{"customer_id": s[0], "name": s[1], "alias_names": s[2], "tax_id": s[3]} for s in SHOPS.values()],
        "ship_to": [{"customer_id": s[0], "ship_to_id": s[4], **dict(zip(("name", "line1", "city", "state", "postal_code"), s[5]))} for s in SHOPS.values()],
        "items": [{"item_number": o[0], "ean": OIL_EAN[o[0]], "case_ean": "1" + ean13("0" + OIL_EAN[o[0]][:11])[1:], "description": o[1], "description_it": o[2], "description_en": o[3], "bottles_per_case": o[4], "cases_per_layer": o[5]} for o in OILS],
        "uom": [{"uom_code": "CT", "aliases": "caja|cajas|cartone|cartoni|case|cases|carton|cartons|cj"}, {"uom_code": "UD", "aliases": "ud|uds|unidad|unidades|botella|botellas|bottiglia|bottiglie|pz|bottle|bottles"}],
        "prices": [{"customer_id": s[0], "item_number": o[0], "uom_code": "CT" if s[7] else "UD", "price": f"{o[6] * (o[4] if s[7] else 1):.2f}", "discount_pct": s[6]} for s in SHOPS.values() for o in OILS],
        "promotions": [{"code": "OTOÑO26", "ends": "2026-11-30", "open": "no"}, {"code": "NAVIDAD26", "ends": "2027-01-06", "open": "yes"}]}, rules_of("food_orders"))


# ================================================================== travel_retail_orders

GOODS = [  # code, description, pieces in a case, price EUR, replaced by
    ("PF-1180", "Eau de parfum Amber Dusk 50 ml", 12, 38.50, ""), ("PF-1185", "Eau de parfum Amber Dusk 100 ml", 6, 57.00, ""), ("PF-1240", "Eau de toilette Sea Cedar 100 ml", 6, 44.20, ""),
    ("PF-1010", "Eau de parfum First Light 50 ml", 12, 35.00, "PF-1012"), ("PF-1012", "Eau de parfum First Light 50 ml, new bottle", 12, 36.50, ""), ("GS-2201", "Gift set Amber Dusk travel", 4, 61.75, ""),
    ("CF-3300", "Dark chocolate selection 400 g", 10, 9.80, ""), ("CF-3310", "Milk chocolate selection 400 g", 10, 9.80, ""), ("CF-3355", "Date and pistachio pralines 250 g", 12, 11.40, ""),
    ("AC-4100", "Sunglasses Riva, black", 20, 48.00, ""), ("AC-4120", "Sunglasses Riva, tortoise", 20, 48.00, ""), ("AC-4305", "Travel adapter, 4 plugs", 24, 12.60, ""),
    ("PF-1300", "Eau de parfum Night Orchid 50 ml", 12, 41.00, ""), ("PF-1305", "Eau de parfum Night Orchid 100 ml", 6, 62.50, ""), ("PF-1410", "Eau de toilette Vetiver Coast 75 ml", 12, 39.90, ""),
    ("PF-1415", "Aftershave balm Vetiver Coast 100 ml", 12, 21.60, ""), ("GS-2210", "Gift set Night Orchid travel", 4, 66.00, ""), ("GS-2230", "Miniature set, 5 fragrances", 8, 34.25, ""),
    ("SK-5010", "Hand cream trio 3 x 30 ml", 24, 9.95, ""), ("SK-5025", "Sun care set SPF 50", 12, 18.40, ""), ("CF-3365", "Butter biscuits in tin 340 g", 12, 7.90, ""), ("CF-3380", "Salted caramel truffles 300 g", 10, 10.60, ""),
    ("AC-4210", "Silk scarf Harbour, blue", 10, 27.50, ""), ("AC-4330", "Power bank 10 000 mAh", 20, 19.80, ""), ("AC-4350", "Neck pillow, foldable", 16, 11.90, ""), ("AC-4400", "Luggage tag set, leather", 30, 6.75, ""),
]
GOOD = {g[0]: g for g in GOODS}
GOOD_EAN = {g[0]: ean13(f"54123450{i:04d}") for i, g in enumerate(GOODS, 210)}
USD = 1.12
OPERATORS = {
    "gulf": ("TR-0107", "Gulf Gate Duty Free LLC", "Gulf Gate", "USD", "GG-T1", ("Gulf Gate Duty Free, Terminal 1 stores", "Cargo Village Gate 7", "Muscat", "", "")),
    "atoll": ("TR-0119", "Atoll Island Shops Pvt Ltd", "Atoll Shops", "USD", "AT-01", ("Atoll Island Shops, bonded warehouse", "Hithaadhoo Port Road 3", "Addu City", "", "")),
    "savanna": ("TR-0142", "Savanna Airport Retail Ltd", "Savanna Retail", "EUR", "SV-02", ("Savanna Airport Retail, airside store", "Airport North Road 12", "Nairobi", "", "")),
    "nordlys": ("TR-0158", "Nordlys Ferry Shops AB", "Nordlys Ferry", "EUR", "NF-01", ("Nordlys Ferry Shops, quay store", "Stadsgårdskajen 22", "Stockholm", "", "")),
    "andes": ("TR-0163", "Andes Duty Free S.A.", "Andes Duty Free", "USD", "AD-CAL", ("Andes Duty Free, bonded store", "Av. Elmer Faucett 3100", "Callao", "", "")),
    "coral": ("TR-0171", "Coral Bay Airport Shops Lda", "Coral Bay Airport Shops", "EUR", "CB-SID", ("Coral Bay Airport Shops", "Terminal road 2", "Espargos", "", "")),
}


def good(code: str, qty: int, unit: str = "PCS", price: float | None = None, ean: str | None = None) -> dict[str, Any]:
    return {"code": code, "qty": qty, "unit": unit, "price": price, "ean": ean or GOOD_EAN[code]}


def price_of(code: str, currency: str) -> float:
    return round(GOOD[code][3] * (USD if currency == "USD" else 1), 2)


def travel_order(op: str, no: str, date: str, want: str, lines: list[dict], flags: tuple = (), currency: str | None = None, scanned: float | None = None, kind: str = "PURCHASE ORDER", pen: dict[int, int] | None = None, status: str | None = None, draw: Any = None, finish: Any = None) -> tuple[Any, dict]:
    cid, name, _, own, ship_id, to = OPERATORS[op]
    currency = currency or own
    rows = []
    for ln in lines:
        price = ln["price"] or round(price_of(ln["code"], currency) * (GOOD[ln["code"]][2] if ln["unit"] == "CASE" else 1), 2)
        rows.append({**ln, "price": price, "amount": round(price * ln["qty"], 2), "name": GOOD[ln["code"]][1], "uom": "case" if ln["unit"] == "CASE" else "pcs"})
    total = round(sum(r["amount"] for r in rows), 2)
    if draw:
        pdf = draw({"no": no, "date": date, "want": want, "to": to, "name": name, "rows": rows, "total": total, "currency": currency, "day": lambda d: day(d, "text")})
    elif op == "gulf":
        L = Look(size=9, accent="#6b1f4a", page=A4)
        pdf = L.pdf(L.side(f"<b><font size=15>{name}</font></b>\nPO Box 1190, Muscat, Oman", f"<b><font size=13>{kind}</font></b>\nNo. {no}\nDate {day(date, 'text')}"), 0,
                    L.side("Supplier\nExample Travel Retail Supply\nDubai desk", f"Deliver to\n{to[0]}\n{to[1]}\n{to[2]}", f"Required {day(want, 'text')}\nFCA Antwerp\nCurrency {currency}", box=True), 0,
                    L.table(["#", "Barcode", "Item code", "Description", "Qty", "Unit", "Price", "Amount"], [[i, r["ean"], r["code"], r["name"], r["qty"], r["uom"], num(r["price"]), num(r["amount"])] for i, r in enumerate(rows, 1)], [22, 88, 56, 168, 36, 36, 50, 66]), 0,
                    L.text(f"Total {currency} {num(total)}", "b"))
    elif op == "atoll":
        s = Sheet(A4)
        s.text(36, 50, "ATOLL ISLAND SHOPS PVT LTD", "Times-Bold", 17)
        s.text(36, 66, "Hithaadhoo, Addu City, Maldives", "Times-Roman", 10)
        s.text(559, 50, f"ORDER FORM {no}", "Times-Bold", 13, right=True)
        s.text(559, 66, day(date, "eu"), "Times-Roman", 10, right=True)
        s.text(36, 96, "To: Example Travel Retail Supply", "Times-Roman", 11)
        s.text(36, 112, f"Ship to: {to[0]}, {to[1]}, {to[2]}", "Times-Roman", 11)
        s.text(36, 128, f"Cut-off for vessel: {day(want, 'eu')}      All prices {currency}, FCA Antwerp", "Times-Roman", 11)
        y = s.table(36, 146, [("Barcode", 96), ("Description", 208), ("Qty", 60), ("Unit", 44), ("Price", 52), ("Value", 63)], [[r["ean"], r["name"], r["qty"], r["uom"], num(r["price"]), num(r["amount"])] for r in rows], "Times-Roman", 10, pad=9)
        s.text(559, y + 20, f"Order value {currency} {num(total)}", "Times-Bold", 11, right=True)
        for i, q in (pen or {}).items():  # the buyer strikes a quantity out and writes another beside it
            line_y = 146 + 10 * 1.25 + 9 + (i - 0.5) * (10 * 1.25 + 9)
            s.c.setStrokeColorRGB(0.08, 0.12, 0.45)
            s.rule(341, line_y + 1, 362, 1.4)
            s.hand(366, line_y + 6, q, 18)
            rows[i - 1]["qty"] = q
        s.text(36, 700, "Approved by", "Times-Roman", 10)
        s.hand(100, 700, "Ibrahim N.", 20)
        pdf = s.pdf()
    else:
        L = Look("Courier", 9, "#000000", grid=False, page=A4)
        pdf = L.pdf(L.text("SAVANNA AIRPORT RETAIL LTD", "h"), L.text(f"{kind} {no}   {day(date, 'eu')}   DELIVERY {day(want, 'eu')}", "b"), 0, L.text(f"SHIP TO: {to[0].upper()}, {to[1].upper()}, {to[2].upper()}"), L.text(f"CURRENCY {currency}"), 0,
                    L.table(["ITEM", "BARCODE", "DESCRIPTION", "QTY", "UNIT", "PRICE", "AMOUNT"], [[r["code"], r["ean"], r["name"].upper(), r["qty"], r["uom"].upper(), num(r["price"]), num(r["amount"])] for r in rows], [58, 92, 180, 36, 40, 50, 66]), 0, L.text(f"TOTAL {currency} {num(total)}", "b"))
    if scanned is not None:
        pdf = scan(pdf, scanned)
    if finish:
        pdf = finish(pdf)
    if isinstance(pdf, busy_week.Mail):  # a mail gives the item codes and prices, but no barcodes and no line amounts
        rows = [{**r, "ean": None, "amount": None} for r in rows]
    f = {"header.po_number": no, "header.po_date": date, "header.requested_delivery_date": want, "header.currency": currency, "header.order_total": total, "resolved.customer_id": cid, "resolved.ship_to_id": ship_id}
    exp = {"document_type": "purchase_order", "status": status or (HOLD if flags else SENT), "fields": f,
           "lines": [{"barcode": r["ean"], "resolved.item_number": r["code"], "quantity": r["qty"], "resolved.uom_code": r["unit"], "unit_price": r["price"], "amount": r["amount"]} for r in rows]}
    if flags:
        exp["flags_include"] = list(flags)
    return pdf, exp


def travel_workbook() -> tuple[bytes, dict]:
    import openpyxl

    rows = [good("CF-3300", 60), good("CF-3355", 48), good("PF-1240", 18), good("AC-4305", 48)]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PO"
    total = sum(price_of(r["code"], "EUR") * r["qty"] for r in rows)
    for r in [["Savanna Airport Retail Ltd"], ["Purchase order", "SAR-7120"], ["Date", "2026-12-17"], ["Delivery", "2027-01-18"], ["Ship to", "Savanna Airport Retail, airside store, Airport North Road 12, Nairobi"], ["Currency", "EUR"], [],
              ["Item", "Barcode", "Description", "Qty", "Unit", "Price", "Amount"], *[[r["code"], r["ean"], GOOD[r["code"]][1], r["qty"], "pcs", price_of(r["code"], "EUR"), round(price_of(r["code"], "EUR") * r["qty"], 2)] for r in rows],
              [], ["Total", None, None, None, None, None, round(total, 2)]]:
        ws.append(r)
    wb.properties.created = wb.properties.modified = __import__("datetime").datetime(2026, 12, 17)
    buf = io.BytesIO()
    wb.save(buf)
    _, exp = travel_order("savanna", "SAR-7120", "2026-12-17", "2027-01-18", rows)
    return buf.getvalue(), exp


def travel_retail_orders() -> None:
    e = GOOD_EAN["PF-1185"]
    typo = e[:9] + e[10] + e[9] + e[11:] if e[9] != e[10] else e[:-1] + str((int(e[-1]) + 1) % 10)
    first = [good("PF-1180", 48), good("PF-1185", 24), good("CF-3300", 100), good("CF-3310", 100), good("AC-4100", 40)]
    docs = {
        "gulf_1": travel_order("gulf", "GGDF-55810", "2026-12-14", "2027-01-11", first),
        "gulf_2": travel_order("gulf", "GGDF-55823", "2026-12-15", "2027-01-12", [good("PF-1185", 18, ean=typo), good("PF-1240", 24), good("CF-3355", 60)], ("barcode_wrong",)),
        "gulf_3": travel_order("gulf", "GGDF-55831", "2026-12-16", "2027-01-15", [good("PF-1010", 24), good("GS-2201", 20), good("AC-4120", 20)], ("item_replaced",)),
        "gulf_4": travel_order("gulf", "GGDF-55840", "2026-12-16", "2027-01-15", [good("PF-1180", 24, price=34.12), good("CF-3300", 50), good("CF-3310", 50), good("AC-4305", 24)], ("price_differs",)),
        "gulf_5_reminder": travel_order("gulf", "GGDF-55810", "2026-12-14", "2027-01-11", first, ("duplicate_order",), kind="ORDER REMINDER"),
        "atoll_1": travel_order("atoll", "AIS/26/311", "2026-12-14", "2027-01-08", [good("PF-1180", 36), good("CF-3300", 80), good("AC-4100", 20)], scanned=0.9),
        "atoll_2": travel_order("atoll", "AIS/26/314", "2026-12-15", "2027-01-08", [good("PF-1240", 40), good("CF-3355", 24)], ("broken_case",), scanned=-1.2),
        "atoll_3_pen": travel_order("atoll", "AIS/26/318", "2026-12-16", "2027-01-15", [good("PF-1185", 12), good("CF-3310", 40), good("GS-2201", 16)], ("line_amount",), scanned=0.6, pen={2: 90}),
        "atoll_4": travel_order("atoll", "AIS/26/322", "2026-12-17", "2027-01-15", [good("CF-3300", 60), good("PF-1012", 24), good("AC-4305", 48), good("CF-3300", 60)], ("ordered_twice",), scanned=-0.7),
        "savanna_1": travel_order("savanna", "SAR-7098", "2026-12-14", "2027-01-11", [good("PF-1180", 6, "CASE"), good("PF-1012", 4, "CASE"), good("CF-3355", 10, "CASE")]),
        "savanna_2": travel_order("savanna", "SAR-7105", "2026-12-15", "2027-01-12", [good("AC-4100", 40), good("AC-4120", 40)], ("wrong_currency",), currency="USD"),
        "savanna_3": travel_order("savanna", "SAR-7111", "2026-12-16", "2027-01-18", [good("PF-1240", 30), good("PF-1185", 18), good("GS-2201", 12), good("CF-3310", 70)]),
    }
    files, cases = sort_out(docs | busy_week.travel(travel_order, good, GOOD, OPERATORS, GOOD_EAN, price_of))
    files["savanna_4.xlsx"], x = travel_workbook()
    cases.append({"id": "savanna-4-excel", "file": "docs/savanna_4.xlsx", "expect": x})
    write("travel_retail_orders", files, cases, {
        "customers": [{"customer_id": o[0], "name": o[1], "alias_names": o[2], "currency": o[3]} for o in OPERATORS.values()],
        "outlets": [{"customer_id": o[0], "ship_to_id": o[4], "name": o[5][0], "line1": o[5][1], "city": o[5][2]} for o in OPERATORS.values()],
        "items": [{"item_number": g[0], "ean": GOOD_EAN[g[0]], "description": g[1], "case_pack": g[2], "replaced_by": g[4]} for g in GOODS],
        "uom": [{"uom_code": "PCS", "aliases": "pc|pcs|piece|pieces|ea|each|unit|units"}, {"uom_code": "CASE", "aliases": "case|cases|cs|ctn|carton|cartons"}],
        "prices": [{"item_number": g[0], "currency": c, "price": f"{price_of(g[0], c):.2f}"} for g in GOODS for c in ("EUR", "USD")]}, rules_of("travel_retail_orders"))


# ================================================================== invoice_matching


def ust(base: str) -> str:
    p = 10
    for c in base:
        p = 2 * ((int(c) + p) % 10 or 10) % 11
    return f"DE{base}{(11 - p) % 10}"


SUPPLIERS = {  # id, name, address, VAT number, rate, cash discount, days, net days
    "rhein": ("100204", "Rheintal Verpackungen GmbH", "Industriestr. 18, 55218 Ingelheim", ust("81442906"), 19, 2, 14, 30),
    "keller": ("100317", "Keller Industriebedarf KG", "Am Güterbahnhof 5, 99085 Erfurt", ust("26093718"), 19, 3, 10, 30),
    "borealis": ("100588", "Borough Refractories Ltd", "Kiln Lane 4, Stoke-on-Trent ST4 2QH, United Kingdom", "GB 000 7716 38", 0, 0, 0, 45),
    "voss": ("100342", "Voss Werkzeughandel e. K.", "Hafenstraße 71, 67061 Ludwigshafen", ust("30551872"), 19, 2, 10, 30),
    "hansa": ("100411", "Hansa Chemiehandel GmbH", "Speicherstraße 9, 28195 Bremen", ust("11873604"), 19, 3, 14, 45),
    "severn": ("100602", "Severn Abrasives Ltd", "Bristol Road 240, Gloucester GL1 5SU, United Kingdom", "GB 000 3380 91", 0, 0, 0, 30),
}
PARTS = {  # our number: description, unit, price, per
    "V-40012": ("Faltkarton 400 x 300 x 200, 2-wellig", "St", 84.50, 100), "V-40018": ("Faltkarton 600 x 400 x 300, 2-wellig", "St", 146.00, 100), "V-41100": ("Stretchfolie 500 mm, 23 my", "Rolle", 7.85, 1), "V-41250": ("Kantenschutzleiste 45 x 45 x 1200", "St", 38.20, 100),
    "V-41310": ("Trockenmittelbeutel 50 g", "St", 21.90, 100), "I-70551": ("Schnittschutzhandschuh Gr. 9", "Paar", 11.40, 1), "I-70620": ("Diamant-Trennscheibe 230 mm", "St", 64.90, 1), "I-71004": ("Hydrauliköl HLP 46, 20 l", "Kanister", 58.75, 1),
    "I-71130": ("Absaugschlauch 100 mm, Meterware", "m", 14.30, 1), "R-90010": ("Alumina brick 230 x 114 x 64, 90 %", "pcs", 6.45, 1), "R-90044": ("Refractory mortar, 25 kg bag", "bag", 41.20, 1), "R-90112": ("Ceramic fibre blanket 25 mm, roll", "roll", 73.60, 1),
    "V-41420": ("Holzpalette EUR, neu", "St", 13.90, 1), "V-41505": ("Klebeband braun 50 mm x 66 m", "Rolle", 1.85, 1), "I-71205": ("Bohrersatz HSS-Co, 25-teilig", "Satz", 48.90, 1), "I-71260": ("Drehmomentschlüssel 40-200 Nm", "St", 96.50, 1), "I-71315": ("Fächerscheibe 125 mm, K60", "St", 3.20, 1),
    "C-60010": ("Natronlauge 50 %, 30 kg", "Kanister", 24.60, 1), "C-60022": ("Salzsäure 31 %, 30 kg", "Kanister", 21.90, 1), "C-60035": ("Isopropanol technisch, 200 l", "Fass", 318.00, 1), "C-60041": ("Aceton technisch, 200 l", "Fass", 296.50, 1), "C-60058": ("Destilliertes Wasser, 1000 l", "IBC", 142.00, 1),
    "C-60063": ("Glasreiniger Konzentrat, 10 l", "Kanister", 31.40, 1), "C-60070": ("Kühlschmierstoff, 200 l", "Fass", 512.00, 1), "C-60084": ("Entschäumer, 25 kg", "Kanister", 87.30, 1), "C-60099": ("Ceroxid Poliermittel, 20 kg", "Eimer", 264.00, 1), "C-60105": ("Zitronensäure, 25 kg", "Sack", 38.75, 1),
    "C-60112": ("Soda leicht, 25 kg", "Sack", 16.20, 1), "C-60126": ("Kaliumcarbonat, 25 kg", "Sack", 54.10, 1), "C-60133": ("Aluminiumhydroxid, 25 kg", "Sack", 29.80, 1), "C-60147": ("Flockungsmittel, 25 kg", "Sack", 93.40, 1), "C-60151": ("Ölbinder Granulat, 20 kg", "Sack", 14.95, 1),
    "C-60168": ("Bremsenreiniger 600 ml", "Dose", 2.95, 1), "C-60174": ("Schutzgas-Prüfspray 400 ml", "Dose", 5.60, 1), "A-80015": ("Diamond pad 100 mm, grit 200", "pcs", 18.70, 1), "A-80022": ("Diamond pad 100 mm, grit 800", "pcs", 19.40, 1), "A-80038": ("Silicon carbide powder F220, 25 kg", "bag", 77.80, 1),
    "A-80044": ("Felt polishing wheel 300 mm", "pcs", 42.10, 1), "A-80059": ("Cup wheel 150 mm, resin bond", "pcs", 128.00, 1), "A-80061": ("Cork belt 1650 x 100 mm", "pcs", 26.30, 1), "A-80077": ("Edge grinding belt, zirconia, P80", "pcs", 9.45, 1),
}


def part(no: str, qty: float, price: float | None = None) -> dict[str, Any]:
    d, unit, p, per = PARTS[no]
    return {"no": no, "what": d, "qty": qty, "unit": unit, "price": price or p, "per": per}


def extra(what: str, amount: float) -> dict[str, Any]:
    return {"no": None, "what": what, "qty": 1, "unit": "psch", "price": amount, "per": 1}


def invoice(sup: str, no: str, date: str, po: str, note: str, lines: list[dict], flags: tuple = (), vat: float | None = None, discount: tuple | None = None, vat_id: str | None = None, scanned: float | None = None, wrong_total: float = 0, draw: Any = None, finish: Any = None) -> tuple[Any, dict]:
    sid, name, where, own_id, rate, sk, sk_days, net_days = SUPPLIERS[sup]
    rate = rate if vat is None else vat
    sk, sk_days = discount or (sk, sk_days)
    vat_id = vat_id or own_id
    for ln in lines:
        ln["amount"] = round(ln["qty"] * ln["price"] / ln["per"] + 1e-9, 2)
    net = round(sum(ln["amount"] for ln in lines) + wrong_total, 2)
    tax = round(net * rate / 100 + 1e-9, 2)
    gross = round(net + tax, 2)
    us = "Beispiel Spezialglas GmbH\nGlashüttenweg 1\n55120 Mainz"
    n = lambda v, dec=2: num(v, "de", dec)  # noqa: E731
    if draw:
        pdf = draw({"no": no, "date": date, "po": po, "note": note, "name": name, "where": where, "vat_id": vat_id, "us": us, "lines": lines, "net": net, "tax": tax, "gross": gross, "rate": rate, "sk": sk, "sk_days": sk_days, "net_days": net_days,
                    "n": n, "day": lambda d: day(d, "text" if sup == "severn" else "de")})
    elif sup == "rhein":
        L = Look(size=9, accent="#0f4c81", page=A4)
        pdf = L.pdf(L.side(f"<b><font size=14>{name}</font></b>\n{where}", f"<b><font size=14>Rechnung</font></b>\nRechnungsnummer {no}\nRechnungsdatum {day(date, 'de')}\nLieferschein {note}"), 0, L.side(us, f"Ihre Bestellung {po}\nIhre USt-IdNr. {ust('90012345')}\nUnsere USt-IdNr. {vat_id}"), 0,
                    L.table(["Pos.", "Ihre Material-Nr.", "Bezeichnung", "Menge", "Preis EUR", "Betrag EUR"], [[i * 10, r["no"] or "", r["what"], f"{n(r['qty'], 0)} {r['unit']}", n(r["price"]) + (f" / {r['per']} {r['unit']}" if r["per"] > 1 else ""), n(r["amount"])] for i, r in enumerate(lines, 1)], [32, 78, 196, 72, 82, 66]), 0,
                    L.side("", f"Nettobetrag EUR {n(net)}\nMwSt. {rate:g} % EUR {n(tax)}\n<b>Rechnungsbetrag EUR {n(gross)}</b>"), 0,
                    L.text((f"Zahlbar innerhalb {sk_days} Tagen mit {sk:g} % Skonto, " if sk else "Zahlbar ") + f"innerhalb {net_days} Tagen netto."), 0, L.text("Es gelten unsere Allgemeinen Geschäftsbedingungen. Die Ware bleibt bis zur vollständigen Bezahlung unser Eigentum.", "small"))
    elif sup == "keller":
        L = Look("Times-Roman", 10, "#333333", grid=False, page=A4)
        pdf = L.pdf(L.text("KELLER INDUSTRIEBEDARF KG", "h"), L.text(f"{where}  |  USt-IdNr. {vat_id}"), 0, L.text(us), 0, L.text(f"<b>RECHNUNG Nr. {no}</b> vom {day(date, 'de')}"), L.text(f"Bestell-Nr. {po}   Lieferschein {note}"), 0,
                    L.table(["Menge", "Einheit", "Artikel", "Einzelpreis", "Gesamt"], [[n(r["qty"], 0), r["unit"], r["what"] + (f"\nMat. {r['no']}" if r["no"] else ""), n(r["price"]), n(r["amount"])] for r in lines], [52, 58, 260, 74, 78]), 0,
                    L.text(f"Warenwert netto {n(net)} EUR"), L.text(f"zzgl. {rate:g} % Mehrwertsteuer {n(tax)} EUR"), L.text(f"<b>Zu zahlen {n(gross)} EUR</b>"), 0,
                    L.text((f"Bei Zahlung binnen {sk_days} Tagen {sk:g} % Skonto, sonst " if sk else "Zahlbar ") + f"{net_days} Tage netto."))
    else:
        L = Look(size=9.5, accent="#7a3b12", page=A4, grid=False)
        pdf = L.pdf(L.side(f"<b><font size=15>{name}</font></b>\n{where}\nVAT No. {vat_id}", f"<b>INVOICE {no}</b>\nDate {day(date, 'text')}\nYour order {po}\nDelivery note {note}"), 0, L.text(us), 0,
                    L.table(["Material", "Description", "Quantity", "Unit price", "Amount EUR"], [[r["no"] or "", r["what"], f"{num(r['qty'], 'en', 0)} {r['unit']}", num(r["price"]), num(r["amount"])] for r in lines], [70, 220, 76, 70, 80]), 0,
                    L.text(f"Net total EUR {num(net)}"), L.text(f"VAT {rate:g}% EUR {num(tax)}" + ("  (export, zero rated)" if not rate else "")), L.text(f"<b>Total due EUR {num(gross)}</b>"), 0, L.text(f"Payment within {net_days} days, no cash discount."))
    if scanned is not None:
        pdf = scan(pdf, scanned)
    if finish:
        pdf = finish(pdf)
    f = {"header.invoice_number": no, "header.invoice_date": date, "header.delivery_note": note, "header.supplier_vat_id": vat_id, "header.po_number": po, "header.net_total": net, "header.vat_pct": rate, "header.vat_amount": tax, "header.total_due": gross,
         "header.cash_discount_pct": sk or None, "header.cash_discount_days": sk_days or None, "header.net_days": net_days, "resolved.vendor_id": sid}
    exp = {"document_type": "vendor_invoice", "status": HOLD if flags else SENT, "fields": f, "lines": [{"item_number": r["no"], "quantity": r["qty"], "unit_price": r["price"], "price_unit": r["per"], "amount": r["amount"]} for r in lines]}
    if flags:
        exp["flags_include"] = list(flags)
    return pdf, exp


def reminder() -> bytes:
    L = Look(size=10, accent="#0f4c81", page=A4)
    return L.pdf(L.text("Rheintal Verpackungen GmbH", "h"), L.text("Industriestr. 18, 55218 Ingelheim"), 0, L.text("Beispiel Spezialglas GmbH\nGlashüttenweg 1\n55120 Mainz"), 0, L.text("Zahlungserinnerung", "b"), 0,
                 L.text("Sicher haben Sie es nur übersehen: Die folgende Rechnung ist noch offen."), 0, L.table(["Rechnung", "Datum", "Fällig", "Offen EUR"], [["RV-260871", "02.11.2026", "02.12.2026", "1.204,28"]], [120, 100, 100, 100]), 0, L.text("Dies ist keine neue Rechnung."))


def invoice_matching() -> None:
    bad_vat = SUPPLIERS["rhein"][3][:-2] + SUPPLIERS["rhein"][3][-1] + SUPPLIERS["rhein"][3][-2]
    P, orders = part, []

    def ordered(sup: str, po: str, *rows: tuple) -> None:  # number, ordered, received, billed before
        orders.extend({"po_number": po, "vendor_id": SUPPLIERS[sup][0], "line": i * 10, "item_number": r[0], "description": PARTS[r[0]][0], "ordered": r[1], "received": r[2], "billed": r[3], "price": PARTS[r[0]][2], "price_unit": PARTS[r[0]][3], "account": {"V": "604000", "I": "608500", "R": "602000", "C": "602500", "A": "602800"}[r[0][0]]}
                      for i, r in enumerate(rows, 1))

    ordered("rhein", "4500871120", ("V-40012", 6000, 6000, 0), ("V-41100", 120, 120, 0))
    ordered("rhein", "4500871188", ("V-40018", 4000, 3200, 0), ("V-41250", 2500, 2500, 0))
    ordered("rhein", "4500871240", ("V-41310", 20000, 20000, 0), ("V-40012", 3000, 3000, 0), ("V-41100", 60, 60, 0))
    ordered("rhein", "4500871301", ("V-40018", 2000, 2000, 0))
    ordered("rhein", "4500871355", ("V-40012", 8000, 8000, 0), ("V-40018", 1500, 1500, 0), ("V-41250", 1000, 1000, 0), ("V-41310", 5000, 5000, 0))
    ordered("keller", "4500870988", ("I-70551", 240, 240, 0), ("I-70620", 12, 12, 0))
    ordered("keller", "4500871015", ("I-71004", 30, 30, 0))
    ordered("keller", "4500871077", ("I-71130", 150, 150, 0), ("I-70551", 100, 100, 60))
    ordered("keller", "4500871096", ("I-70620", 20, 20, 0), ("I-71004", 10, 10, 0))
    ordered("borealis", "4500870850", ("R-90010", 4800, 4800, 0), ("R-90044", 60, 60, 0))
    ordered("borealis", "4500870902", ("R-90112", 45, 45, 0))
    ordered("borealis", "4500870941", ("R-90010", 2400, 2400, 0))
    docs = {
        "rheintal_1": invoice("rhein", "RV-261204", "2026-12-08", "4500871120", "L-55810", [P("V-40012", 6000), P("V-41100", 120)]),
        "rheintal_2": invoice("rhein", "RV-261211", "2026-12-09", "4500871188", "L-55834", [P("V-40018", 4000), P("V-41250", 2500)], ("billed_more_than_received",)),
        "rheintal_3": invoice("rhein", "RV-261219", "2026-12-10", "4500871240", "L-55851", [P("V-41310", 20000), P("V-40012", 3000, 91.20), P("V-41100", 60)], ("price_above_order",)),
        "rheintal_4": invoice("rhein", "RV-261226", "2026-12-14", "4500871301", "L-55877", [P("V-40018", 2000)], ("vat_number_wrong",), vat_id=bad_vat),
        "rheintal_5": invoice("rhein", "RV-261233", "2026-12-15", "4500871355", "L-55902", [P("V-40012", 8000), P("V-40018", 1500), P("V-41250", 1000), P("V-41310", 5000)]),
        "keller_1": invoice("keller", "2026-4417", "2026-12-08", "4500870988", "88120", [P("I-70551", 240), P("I-70620", 12)], scanned=0.9),
        "keller_2": invoice("keller", "2026-4431", "2026-12-10", "4500871015", "88143", [P("I-71004", 30), extra("Gefahrgutzuschlag", 45.0)], ("order_line_not_found",), scanned=-1.1),
        "keller_3": invoice("keller", "2026-4440", "2026-12-14", "4500871077", "88167", [P("I-71130", 150), P("I-70551", 60)], ("billed_more_than_received",), scanned=0.6),
        "keller_4": invoice("keller", "2026-4452", "2026-12-16", "4500871096", "88190", [P("I-70620", 20), P("I-71004", 10)], ("cash_discount_lost",), discount=(2, 10), scanned=-0.7),
        "borough_1": invoice("borealis", "BR/11872", "2026-12-07", "4500870850", "DN 40118", [P("R-90010", 4800), P("R-90044", 60)]),
        "borough_2": invoice("borealis", "BR/11890", "2026-12-11", "4500870902", "DN 40131", [P("R-90112", 45)], ("vat_rate",), vat=20),
        "borough_3": invoice("borealis", "BR/11904", "2026-12-15", "4500870941", "DN 40152", [P("R-90010", 2400)], ("net_total_wrong",), wrong_total=90),
    }
    files, cases = sort_out(docs | busy_week.invoices(invoice, part, extra, ordered, PARTS, SUPPLIERS))
    files["rheintal_1_again.pdf"] = scan(docs["rheintal_1"][0], 1.0)
    cases.append({"id": "rheintal-1-second-copy", "file": "docs/rheintal_1_again.pdf", "expect": {**docs["rheintal_1"][1], "status": HOLD, "flags_include": ["duplicate_invoice"]}})
    pair = [invoice("keller", "2026-4460", "2026-12-17", "4500871102", "88203", [P("I-70551", 80)]), invoice("borealis", "BR/11911", "2026-12-17", "4500870977", "DN 40160", [P("R-90044", 25)])]
    files["batch_of_two.pdf"] = scan(join(pair[0][0], pair[1][0]), -0.6)
    ordered("keller", "4500871102", ("I-70551", 80, 80, 0))
    ordered("borealis", "4500870977", ("R-90044", 25, 25, 0))
    cases.append({"id": "batch-of-two", "file": "docs/batch_of_two.pdf", "expect": {"documents": [x for _, x in pair]}})
    files["payment_reminder.pdf"] = reminder()
    cases.append({"id": "payment-reminder", "file": "docs/payment_reminder.pdf", "expect": {"status": "ignored"}})
    write("invoice_matching", files, cases, {
        "vendors": [{"vendor_id": s[0], "name": s[1], "vat_id": s[3], "vat_pct": s[4], "skonto_pct": s[5], "skonto_days": s[6]} for s in SUPPLIERS.values()], "order_lines": orders}, rules_of("invoice_matching"))


if __name__ == "__main__":
    long_orders()
    food_orders()
    travel_retail_orders()
    invoice_matching()
