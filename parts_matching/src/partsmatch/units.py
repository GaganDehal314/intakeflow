"""Quantities and prices in the unit the item is stocked in.

    '2 BX' of an item that comes 100 to the box       ->  200 each
    '5 C' bolts at $12.40 per C                        ->  500 each at $0.124
    '50 FT' of a chain stocked in 10 ft lengths        ->  5 each

Half of the expensive mistakes in this trade are not a wrong part but the right part times a hundred. So a quantity is
only converted with a number from the item's record or from the document itself. Without one, a question is asked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

EACH, HUNDRED, THOUSAND, DOZEN, PAIR = "EA", "C", "M", "DZ", "PR"
COUNT = {EACH: Decimal(1), HUNDRED: Decimal(100), THOUSAND: Decimal(1000), DOZEN: Decimal(12), PAIR: Decimal(2)}
PACKS = {"BX", "PK", "CS"}
LENGTH = {"IN": Decimal(1), "FT": Decimal(12), "YD": Decimal(36), "MTR": Decimal("39.3700787"), "MM": Decimal("0.0393700787")}
NAMES = {
    EACH: "EA EACH PC PCS PCE PIECE PIECES UN UNIT UNITS ST STK STCK NO NOS NR EACHES QTY SET SETS KIT KITS E", HUNDRED: "C CT100 HUN HUNDRED /C PER100 CPC HND 100 C/PCS", THOUSAND: "M MPC THOU THOUSAND PERM MIL 1000 /M",
    DOZEN: "DZ DOZ DOZEN DZN", PAIR: "PR PAIR PAIRS", "BX": "BX BOX BOXES BXS", "PK": "PK PKG PACK PACKS PKT PACKAGE PACKAGES PCK BAG BAGS BG", "CS": "CS CASE CASES CTN CARTON CARTONS KEG",
    "FT": "FT FEET FOOT LF LFT", "IN": "IN INCH INCHES", "YD": "YD YARD YARDS", "MTR": "MTR METER METERS METRE METRES", "MM": "MM", "LB": "LB LBS POUND POUNDS", "KG": "KG KGS",
    "RL": "RL ROLL ROLLS REEL REELS SPOOL COIL",
}
CODES = {n: code for code, names in NAMES.items() for n in names.split()}
SAY = {EACH: "each", HUNDRED: "hundred", THOUSAND: "thousand", DOZEN: "dozen", PAIR: "pair", "BX": "box", "PK": "pack", "CS": "case", "FT": "ft", "IN": "in", "YD": "yard", "MTR": "metre", "MM": "mm", "LB": "lb", "KG": "kg", "RL": "roll"}
PACK_COLUMN = {"BX": "box_quantity", "PK": "pack_quantity", "CS": "case_quantity"}


def number(v: Any) -> Decimal | None:
    """1,250 and $12.40 and 3 1/2. None when it is not a number."""
    if v is None or isinstance(v, bool) or str(v).strip() == "":
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    s = re.sub(r"[,$€£\s]", "", str(v))
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def plain(d: Decimal | None) -> float | int | None:
    if d is None:
        return None
    return int(d) if d == d.to_integral_value() else float(round(d, 6))


def unit(text: Any) -> tuple[str, Decimal | None]:
    """('BX', 100) for 'BX/100' and 'Box of 100', ('C', None) for 'per 100', ('', None) for an empty field, ('?', None) for an unknown word."""
    s = re.sub(r"[.\"]", "", str(text or "").upper()).strip()
    if not s:
        return "", None
    s = re.sub(r"^(PER|/)\s*", "", s)
    if s in CODES:
        return CODES[s], None
    m = re.fullmatch(r"([A-Z]+)\s*(?:OF|/|-|\()?\s*(\d+)\)?", s) or None
    if m and m[1] in CODES and CODES[m[1]] in PACKS:
        return CODES[m[1]], Decimal(m[2])
    m = re.fullmatch(r"(\d+)\s*(?:/|PER|EA/|PCS?/|EA PER|PCS? PER)?\s*([A-Z]+)", s)
    if m and m[2] in CODES and CODES[m[2]] in PACKS:
        return CODES[m[2]], Decimal(m[1])
    if m and m[1] in ("100", "1000") and CODES.get(m[2]) == EACH:
        return (HUNDRED if m[1] == "100" else THOUSAND), None
    return CODES.get(re.sub(r"[^A-Z0-9]", "", s), "?"), None


@dataclass
class Quantity:
    base: Decimal | None  # in the item's own unit
    unit: str = EACH
    per: Decimal | None = None  # how many stock units one ordered unit is
    note: str = ""  # how it was worked out, when that was more than reading it
    problem: str = ""  # why a person has to look
    question: str = ""


def _feet(item: dict[str, Any], facts: dict[str, Any]) -> Decimal | None:
    """The length in inches of one stocked piece, for goods sold by the length."""
    m = re.fullmatch(r"([\d.]+) ft", str(facts.get("length") or ""))
    return Decimal(m[1]) * 12 if m else None


def convert(quantity: Any, uom: Any, item: dict[str, Any], facts: dict[str, Any] | None = None, said_pack: Decimal | None = None) -> Quantity:
    """The ordered quantity in the item's unit. `said_pack` is a pack size printed in the description ('100/BX')."""
    q = number(quantity)
    code, inside = unit(uom)
    inside = inside or said_pack
    stock, _ = unit(item.get("uom") or EACH)
    if q is None:
        return Quantity(None, stock, problem="no quantity is given", question="How many do you need?")
    if q <= 0:
        return Quantity(None, stock, problem=f"the quantity is {q}", question="How many do you need?")
    if code == "?":
        return Quantity(None, stock, problem=f"the unit \"{uom}\" is not known", question=f"What does the unit \"{uom}\" stand for?")
    bar = _feet(item, facts or {})
    if code == THOUSAND and bar:  # chain and rod: M is a metre, not a thousand pieces
        return Quantity(None, stock, problem="M can mean metres or thousands for goods sold by the length", question="Is that metres or pieces?")
    code = code or stock
    if code == stock:
        per = Decimal(1)
        note = ""
    elif code in COUNT and stock in COUNT:
        per, note = COUNT[code] / COUNT[stock], ""
        note = f"{plain(q)} {SAY[code]} x {plain(COUNT[code])}" if code != EACH else ""
    elif code in PACKS and stock in COUNT:
        ours = number(item.get(PACK_COLUMN[code])) or (number(item.get("box_quantity")) if code == "PK" else None)
        if ours is None and inside is None:
            return Quantity(None, stock, problem=f"your record does not say how many come in a {SAY[code]}", question=f"How many pieces do you expect in a {SAY[code]}?")
        if ours is not None and inside is not None and ours != inside:
            total = q * inside
            return Quantity(total, stock, inside, note=f"{plain(q)} {SAY[code]} x {plain(inside)}", problem=f"they count {plain(inside)} to the {SAY[code]}, you pack {plain(ours)}", question=f"Our {SAY[code]} holds {plain(ours)}. Do you need {plain(total)} pieces?")
        per = (inside if ours is None else ours) or Decimal(1)
        note = f"{plain(q)} {SAY[code]} x {plain(per)}"
    elif code in LENGTH and stock in LENGTH:
        per, note = LENGTH[code] / LENGTH[stock], f"{plain(q)} {SAY[code]} in {SAY[stock]}"
    elif code in LENGTH and bar:
        pieces = q * LENGTH[code] / bar
        whole = pieces.to_integral_value(ROUND_CEILING)
        note = f"{plain(q)} {SAY[code]} in lengths of {plain(bar / 12)} ft"
        if abs(whole - pieces) > Decimal("0.001"):
            return Quantity(whole, stock, LENGTH[code] / bar, note, f"{plain(q)} {SAY[code]} is not a whole number of {plain(bar / 12)} ft lengths; {plain(whole)} would cover it", f"We sell it in {plain(bar / 12)} ft lengths. Do you want {plain(whole)} of them?")
        per = LENGTH[code] / bar
    else:
        return Quantity(None, stock, problem=f"they order by the {SAY[code]}, you stock by the {SAY.get(stock, stock)}", question=f"How many {SAY.get(stock, stock)} do you need?")
    base = round(q * per, 4)
    out = Quantity(base, stock, per, note)
    if stock in COUNT and base != base.to_integral_value():
        out.problem, out.question = f"{plain(q)} {SAY[code]} is not a whole number of pieces", "How many pieces do you need?"
        return out
    lot = number(item.get("sell_multiple"))
    if lot and lot > 1 and base % lot:
        up = (base / lot).to_integral_value(ROUND_CEILING) * lot
        out.problem = f"you sell it in multiples of {plain(lot)}; {plain(base)} would have to be {plain(up)}"
        out.question = f"We sell this in multiples of {plain(lot)}. May we send {plain(up)} instead of {plain(base)}?"
    return out


# ------------------------------------------------------------------ prices


@dataclass
class Price:
    each: Decimal | None  # for one stock unit
    per: Decimal = Decimal(1)  # stock units the written price is for
    note: str = ""
    problem: str = ""


def per_units(price_per: Any, item: dict[str, Any]) -> Decimal | None:
    """How many stock units a price is for: 'C' -> 100, 'BX' -> the box quantity."""
    n = number(price_per)
    if n:
        return n
    code, inside = unit(price_per)
    if code in COUNT:
        return COUNT[code] / COUNT.get(unit(item.get("uom") or EACH)[0], Decimal(1))
    if code in PACKS:
        return inside or number(item.get(PACK_COLUMN[code]))
    if code and code == unit(item.get("uom") or EACH)[0]:
        return Decimal(1)
    return None


def price_on_document(price: Any, price_per: Any, q: Quantity, ordered: Any, extension: Any, item: dict[str, Any]) -> Price:
    """What the document asks per stock unit. The line total, when there is one, proves which unit the price is for."""
    p, total = number(price), number(extension)
    if p is None:
        if total is not None and q.base:
            return Price(total / q.base, note="worked out from the line total")
        return Price(None)
    stated = per_units(price_per, item) if str(price_per or "").strip() else None
    guesses = [x for x in dict.fromkeys([stated, q.per, Decimal(1), Decimal(100), Decimal(1000)]) if x]
    if total is not None and q.base:
        for g in guesses:
            if abs(q.base / g * p - total) <= max(Decimal("0.02"), total * Decimal("0.002")):
                return Price(p / g, g, "" if g in (stated, q.per) else f"the line total shows the price is per {plain(g)}")
        n = number(ordered) or Decimal(0)
        return Price(p / (stated or q.per or Decimal(1)), stated or q.per or Decimal(1), problem=f"{plain(n)} at {plain(p)} does not give the line total of {plain(total)}")
    g = stated or q.per or Decimal(1)
    return Price(p / g, g)


def discrepancy(asked: Decimal, ours: Decimal, tolerance_pct: float) -> str:
    """'' when the two prices agree, otherwise what is wrong in a few words."""
    if ours == 0 or abs(asked - ours) <= max(ours * Decimal(str(tolerance_pct)) / 100, Decimal("0.00005")):
        return ""
    for f in (100, 1000):
        for a, b, word in ((asked, ours * f, "too high"), (asked * f, ours, "too low")):
            if abs(a - b) <= b * Decimal("0.1"):
                return f"about {f} times {word}, so probably a price per {f if word == 'too high' else 1}"
    pct = (asked - ours) / ours * 100
    return f"{pct:+.1f}%"


def money(d: Decimal | None) -> str:
    """0.1240 -> $0.124, 12.4 -> $12.40"""
    if d is None:
        return ""
    s = f"{d:,.4f}"
    whole, dec = s.split(".")
    return f"${whole}.{dec.rstrip('0').ljust(2, '0')}"

