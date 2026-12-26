"""Builds the full test documents and their labels: src/partsmatch/demo_files/.

    python eval/make_documents.py

Companies are invented. The descriptions were written by a model for the blind test (eval/blind), so their wording
does not come from whoever wrote the matcher. Each value is written once: page and label come from it.
"""

from __future__ import annotations

import io
import json
import random
import sys
from pathlib import Path
from typing import Any

import yaml
from openpyxl import Workbook

from partsmatch import sample

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval"))
from make_packs import Look, scan  # noqa: E402

OUT = HERE.parent / "src/partsmatch/demo_files"
US = "Example Industrial Supply\n2200 Commerce Dr\nChicago, IL 60608"
co = sample.build()
ITEMS = {i.number: i for i in co.items}
ROW = {r["item_number"]: r for r in co.tables["items"]}
TWIN = set(co.twins) | set(co.twins.values())
GONE = {n for n, r in ROW.items() if r["status"] != "ACTIVE"}
LINES = [c for s in ("tuning", "heldout") for c in json.loads((HERE / "blind" / f"{s}.json").read_text(encoding="utf-8"))]


class Pick:
    """Hands out blind lines, each once."""

    def __init__(self, seed: int):
        self.pool = random.Random(seed).sample(LINES, len(LINES))

    def __call__(self, count: int, *groups: str, people: tuple[int, ...] = (), kinds: tuple[str, ...] = ("full",)) -> list[dict]:
        got = []
        for c in list(self.pool):
            it = ITEMS.get(c["item"] or c.get("near", ""))
            if it and c["kind"] in kinds and it.number not in TWIN | GONE and (not groups or it.group in groups) and (not people or c["person"] in people):
                got.append(c)
                self.pool.remove(c)
                if len(got) == count:
                    return got
        raise SystemExit(f"only {len(got)} lines for {groups} {people} {kinds}")


pick = Pick(7)
FAST = ("bolt", "nut", "washer", "socket screw", "other screw", "rod")
rnd = random.Random(11)
cases: list[dict[str, Any]] = []


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;")


def label(c: dict, quantity: float | None = None, **more: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"text": c["text"], "kind": c["kind"], "item": c["item"] if c["kind"] == "full" else ""}
    if c["kind"] == "left out":
        out["fits"] = c["fits"]
    if quantity is not None:
        out["quantity"] = quantity
    return out | more


def add(cid: str, title: str, file: str | None, data: bytes, sender: str, subject: str, kind: str, header: dict[str, Any], lines: list[dict], body: str = "", flags: list[str] | None = None) -> None:
    if file:
        (OUT / file).write_bytes(data)
    cases.append({"id": cid, "title": title, **({"file": file} if file else {}), "sender": sender, "subject": subject, **({"body": body} if body else {}), "type": kind, "header": header, "lines": lines, "flags": flags or []})


def rfq_table() -> None:
    L = Look(accent="#285e3b")
    got = pick(16, people=(0, 3, 7)) + pick(2, "bolt", kinds=("left out",))
    rnd.shuffle(got)
    q = [rnd.choice((5, 10, 25, 50, 200)) for _ in got]
    rows = [[n * 10, esc(c["text"]), v, "EA"] for n, (c, v) in enumerate(zip(got, q), 1)]
    pdf = L.pdf(L.side("<b><font size=15>Prairie Grain Systems</font></b>\n4100 County Road 9, Galva, IL 61434", "<b>REQUEST FOR QUOTATION</b>\nRFQ PG-20871\nDate 12/21/2026\nReply by 12/30/2026"), 0,
                L.side(f"<b>Vendor</b>\n{US}", "<b>Contact</b>\nDana Whitlock\ndana@prairiegrain.example"), 0, L.table(["Line", "Description", "Qty", "U/M"], rows, [40, 370, 60, 60]), 0,
                L.text("Quote each line separately. No substitutes without written approval. Certificates of conformance with shipment."))
    add("rfq_table", "Request for quotation, 18 lines", "rfq_prairie_grain.pdf", pdf, "dana@prairiegrain.example", "RFQ PG-20871", "quote_request",
        {"request_number": "PG-20871", "request_date": "2026-12-21", "respond_by": "2026-12-30", "party": "C1001"}, [label(c, v) for c, v in zip(got, q)], flags=["conditions"])


def rfq_scan() -> None:
    L = Look("Courier", 9, "#000000", grid=False)
    got = pick(11, *FAST, "pipe fitting", "seal", "belt", people=(2, 5, 0))
    q = [rnd.choice((2, 4, 12, 20, 100)) for _ in got]
    pdf = L.pdf(L.text("HOLLIS MACHINE &amp; FABRICATION", "h"), L.text("Shop requisition - please price and return"), 0, L.text("REQ NO. 5530          DATE 12-18-2026          NEEDED 01-08-2027"), 0,
                L.table(["QTY", "ITEM"], [[v, esc(c["text"])] for c, v in zip(got, q)], [60, 460]), 0, L.text("Approved: R. Hollis"))
    add("rfq_scan", "Scanned shop requisition, 11 lines", "requisition_hollis_scan.pdf", scan(pdf, rotate=0.8), "shop@hollismachine.example", "Fwd: scan from the shop printer", "quote_request",
        {"request_number": "5530", "request_date": "2026-12-18", "party": "C1002"}, [label(c, v) for c, v in zip(got, q)])


def rfq_sheet() -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Bid list"
    for r in (["Gulf Bend Water Authority"], ["Bid list 26-114", None, None, "Due 01/06/2027"], [], ["Item", "Description", "Qty", "Unit", "Mfr", "Remarks"]):
        ws.append(r)
    got = pick(34, people=(3, 7, 1, 6)) + pick(4, kinds=("left out",)) + pick(3, kinds=("not kept",))
    rnd.shuffle(got)
    q = [rnd.choice((1, 2, 6, 24, 150)) for _ in got]
    for n, (c, v) in enumerate(zip(got, q), 1):
        ws.append([n, c["text"], v, "EA", None, None])
    buf = io.BytesIO()
    wb.save(buf)
    add("rfq_sheet", "Excel bid list, 41 lines", "bid_list_gulf_bend.xlsx", buf.getvalue(), "purchasing@gulfbendwater.example", "RFQ: bid list 26-114, please quote", "quote_request", {"party": "C1003"}, [label(c, v) for c, v in zip(got, q)])


def rfq_email() -> None:
    got = pick(6, people=(1,))
    q = [4, 50, 2, 100, 12, 6]
    body = "Morning,\n\ncan you get me prices on these, boat is on the lift so sooner is better\n\n" + "\n".join(f"{v} - {c['text']}" for c, v in zip(got, q)) + "\n\nship to the yard as usual\n\nthanks\nPete\nAtkins Marine Repair\n(504) 555-0147"
    add("rfq_email", "Parts typed into an email, 6 lines", None, b"", "pete@atkinsmarine.example", "need some prices", "quote_request", {"party": "C1008"}, [label(c, v) for c, v in zip(got, q)], body)


def rfq_long() -> None:
    L = Look("Times-Roman", 8.5, "#6b3410")
    got = pick(118, people=(0, 1, 3, 4, 6, 7)) + pick(12, kinds=("left out",)) + pick(8, kinds=("not kept",))
    rnd.shuffle(got)
    q = [rnd.choice((1, 3, 10, 36, 75, 250, 1200)) for _ in got]
    rows = [[n, f"MV-{70000 + n * 7}", esc(c["text"]), f"{v:,}", "EA"] for n, (c, v) in enumerate(zip(got, q), 1)]
    pdf = L.pdf(L.side("<b><font size=15>Mesa Verde Mining Supply</font></b>\nAnnual stock agreement, inquiry", "Inquiry 2027-003\n15 December 2026"), 0, L.text(f"To: {US}".replace("\n", ", ")), 0,
                L.table(["No.", "Our code", "Material", "Est. quantity", "Unit"], rows, [30, 65, 310, 70, 40]))
    add("rfq_long", "Annual inquiry over several pages, 138 lines", "annual_inquiry_mesa_verde.pdf", pdf, "sourcing@mesaverdemining.example", "Inquiry 2027-003", "quote_request",
        {"request_number": "2027-003", "request_date": "2026-12-15", "party": "C1007"}, [label(c, v, their_part_number=f"MV-{70000 + n * 7}") for n, (c, v) in enumerate(zip(got, q), 1)])


def our_price(cid: str, number: str) -> float:
    r = ROW[number]
    own = [p for p in co.tables["customer_prices"] if p["customer_id"] == cid and p["item_number"] == number and (not p["valid_to"] or p["valid_to"] >= "2026-12-28")]
    pct = next(c["discount_pct"] for c in co.tables["customers"] if c["customer_id"] == cid)
    return float(own[0]["price"]) / float(own[0]["price_per"]) if own else float(r["list_price"]) / float(r["price_per"]) * (1 - pct / 100)


def order(cid: str, no: str, name: str, file: str, sender: str, look: Look, spoil: bool, own_numbers: bool) -> None:
    fast, single = pick(5, *FAST), pick(5, "bearing", "belt", "chain", "seal", "valve", "pipe fitting")
    mine = {x["item_number"]: x["customer_part_number"] for x in co.tables["customer_items"] if x["customer_id"] == cid}
    rows, labels, total = [], [], 0.0
    known = [n for n in mine if n not in TWIN | GONE][:3] if own_numbers else []
    lines = [("", c) for c in fast + single] + [(mine[n], {"text": "", "kind": "full", "item": n}) for n in known]
    rnd.shuffle(lines)
    flags = []
    for n, (their, c) in enumerate(lines, 1):
        per = 100 if ROW[c["item"]]["price_per"] == 100 else 1
        qty = rnd.choice((200, 500, 1000)) if per == 100 else rnd.choice((2, 5, 10))
        price = round(our_price(cid, c["item"]) * per, 2)
        if spoil and n == 3:
            price = round(price * 0.8, 2)
            flags.append("price_differs")
        ext = round(price * qty / per, 2)
        total += ext
        rows.append([n, their, esc(c["text"]) or "per your catalog", f"{qty:,}", "EA", f"{price:,.2f}", "/C" if per == 100 else "/EA", f"{ext:,.2f}"])
        labels.append(label(c, qty, unit_price=price, extension=ext, **({"their_part_number": their} if their else {})))
    pdf = look.pdf(look.side(f"<b><font size=15>{esc(name)}</font></b>", f"<b>PURCHASE ORDER {no}</b>\nDate Dec 22, 2026\nDeliver by Jan 15, 2027\nTerms Net 30"), 0, look.side(f"<b>To</b>\n{US}", f"<b>Ship to</b>\n{esc(name)}\nReceiving dock 2"), 0,
                   look.table(["#", "Our item", "Description", "Qty", "U/M", "Price", "Per", "Amount"], rows, [28, 62, 214, 45, 32, 52, 32, 62]), 0, look.text(f"<b>Order total USD {total:,.2f}</b>"))
    add(f"order_{cid.lower()}", f"Purchase order, {len(rows)} lines" + (", one price is too low" if spoil else ""), file, pdf, sender, f"PO {no}", "purchase_order",
        {"po_number": no, "po_date": "2026-12-22", "requested_delivery_date": "2027-01-15", "order_total": round(total, 2), "party": cid}, labels, flags=flags)


def supplier_pdf() -> None:
    L = Look(accent="#8a1c1c")
    mine = [x for x in co.tables["supplier_items"] if x["supplier_id"] == "S201" and x["item_number"] not in TWIN | GONE]
    rows, labels = [], []
    for n, x in enumerate(rnd.sample(mine, 14)):
        old, up = float(x["cost"]), (1.0, 1.0, 1.06, 0.97)[n % 4]
        new = round(old * up, 2)
        it = ITEMS[x["item_number"]]
        words = next(s for s in it.styles if s != it.description)
        per_m = n % 3 == 0
        shown = round(new * 10, 2) if per_m else new
        rows.append([x["supplier_part_number"], esc(words), "1,000", f"{shown:,.2f}", "M" if per_m else "C", "3 weeks"])
        labels.append({"text": words, "kind": "full", "item": x["item_number"], "their_part_number": x["supplier_part_number"], "unit_price": shown, "lead_time_days": 21, "new_cost": round(shown / (1000 if per_m else 100), 5)})
    pdf = L.pdf(L.side("<b><font size=15>Midland Fastener Import</font></b>\n77 Dock Street, Toledo, OH", "<b>QUOTATION MF-3391</b>\nDecember 19, 2026\nValid until January 31, 2027"), 0, L.text(f"For: {US}".replace("\n", ", ")), 0,
                L.table(["Part", "Description", "Min. qty", "Price USD", "per", "Lead time"], rows, [70, 250, 55, 60, 30, 60]), 0, L.text("C = per 100, M = per 1,000. Freight prepaid over $1,500."))
    add("supplier_pdf", "Supplier's quote with prices per 100 and per 1,000, 14 lines", "quote_midland_fastener.pdf", pdf, "sales@midlandfastener.example", "Quotation MF-3391", "supplier_quote", {"quote_number": "MF-3391", "valid_until": "2027-01-31", "party": "S201"}, labels)


def supplier_sheet() -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(["Continental Bearing Wholesale - quotation Q-88012", None, None, None, None])
    ws.append(["Part No.", "Description", "Brand", "Net price", "Lead time (days)"])
    labels = []
    mine = [x for x in co.tables["supplier_items"] if x["supplier_id"] == "S202" and x["item_number"] not in TWIN | GONE]
    for n, x in enumerate(rnd.sample(mine, 60)):
        it, new = ITEMS[x["item_number"]], round(float(x["cost"]) * (1.04 if n % 5 == 0 else 1.0), 2)
        ws.append([x["supplier_part_number"], it.styles[1], it.brand, new, 5 + n % 4])
        labels.append({"text": it.styles[1], "kind": "full", "item": x["item_number"], "unit_price": new, "new_cost": new})
    buf = io.BytesIO()
    wb.save(buf)
    add("supplier_sheet", "Supplier's price list in Excel, 60 lines", "price_list_continental_bearing.xlsx", buf.getvalue(), "quotes@continentalbearing.example", "Quotation Q-88012", "supplier_quote", {"party": "S202"}, labels)


def not_ours() -> None:
    L = Look()
    pdf = L.pdf(L.text("Great Lakes Pipe &amp; Valve", "h"), L.text("Holiday hours"), 0, L.text("Our counters close at noon on December 24 and open again on January 4. Orders placed online ship on January 5. We thank all customers for a good year."))
    add("newsletter", "A holiday notice, not a request", "holiday_hours.pdf", pdf, "news@greatlakespv.example", "Holiday hours", "ignored", {}, [])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rfq_table()
    rfq_scan()
    rfq_sheet()
    rfq_email()
    order("C1004", "RC-60417", "Redstone Conveyor Co", "order_redstone_conveyor.pdf", "ap@redstoneconveyor.example", Look(accent="#7a2020"), False, True)
    order("C1006", "TP 9902-B", "Tri-County Paper", "order_tri_county_paper.pdf", "buyer@tricountypaper.example", Look("Courier", 8, "#000000"), True, False)
    order("C1005", "LF-331870", "Lakeshore Foods Inc", "order_lakeshore_foods.pdf", "mro@lakeshorefoods.example", Look("Times-Roman", 9, "#1f3a5f", grid=False), False, True)
    supplier_pdf()
    supplier_sheet()
    not_ours()
    rfq_long()
    (OUT / "cases.yaml").write_text("# Made by eval/make_documents.py. All companies are invented.\n" + yaml.safe_dump({"as_of": "2026-12-28", "cases": cases}, sort_keys=False, allow_unicode=True, width=160), encoding="utf-8")
    print(len(cases), "documents,", sum(len(c["lines"]) for c in cases), "lines")


if __name__ == "__main__":
    main()
