"""Reads sizes and maker's numbers: threads, lengths, bearing and belt numbers, pipe sizes.

These need arithmetic and tables, so they are code and not words in a family file. Every reader takes the text that is
still unread, writes what it finds into the facts, and returns the text without what it used.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from fractions import Fraction
from typing import Any

Facts = dict[str, Any]
USED = " ¦ "

# Threads per inch: coarse, fine, then others in use.
INCH = {"#2": (56, 64), "#3": (48, 56), "#4": (40, 48), "#5": (40, 44), "#6": (32, 40, 20, 18), "#8": (32, 36, 18, 15), "#10": (24, 32, 16, 12), "#12": (24, 28, 14, 11), "1/4": (20, 28, 14, 10), "5/16": (18, 24), "3/8": (16, 24), "7/16": (14, 20),
        "1/2": (13, 20), "9/16": (12, 18), "5/8": (11, 18), "3/4": (10, 16), "7/8": (9, 14), "1": (8, 12, 14), "1-1/8": (7, 12, 8), "1-1/4": (7, 12, 8), "1-3/8": (6, 12, 8), "1-1/2": (6, 12, 8), "1-3/4": (5, 8), "2": (4.5, 8)}
METRIC = {"2": (0.4,), "2.5": (0.45,), "3": (0.5,), "4": (0.7,), "5": (0.8,), "6": (1.0,), "8": (1.25, 1.0), "10": (1.5, 1.25, 1.0), "12": (1.75, 1.5, 1.25), "14": (2.0, 1.5), "16": (2.0, 1.5), "18": (2.5, 1.5),
          "20": (2.5, 1.5, 2.0), "22": (2.5, 1.5), "24": (3.0, 2.0), "27": (3.0, 2.0), "30": (3.5, 2.0), "33": (3.5, 2.0), "36": (4.0, 3.0)}

NUM = r"(?:\d{1,3}-\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}|\d{1,4}\.\d+|\.\d+|\d{1,4})"  # 1-1/4, 3/8, 1.25, .375, 2


def inches(s: str) -> str:
    """'1.25', '1-1/4' and '5/4' all become '1-1/4'."""
    whole, _, rest = s.partition("-") if "-" in s else ("0", "", s)
    v = Fraction(whole) + Fraction(rest)
    v = min((Fraction(round(v * 64), 64), v), key=lambda f: (abs(f - v) > Fraction(1, 500), f.denominator))
    w, r = divmod(v, 1)
    return f"{w}-{r}" if w and r else str(w or r)


def mm(v: float | str) -> str:
    return f"{float(v):g} mm"


def _inch_size(s: str) -> str | None:
    s = s.lstrip("#")
    if re.fullmatch(r"\d{1,2}", s) and f"#{s}" in INCH and s != "2":
        return f"#{s}"
    try:
        v = inches(s)
    except (ValueError, ZeroDivisionError):
        return None
    return v if v in INCH else None


def metric_pitch(size: str, which: int = 0) -> str | None:
    p = METRIC.get(size)
    return f"{p[which]:g}" if p and which < len(p) else None


def _length(value: str, unit: str | None, metric: bool) -> str:
    unit = (unit or "").strip().upper().rstrip(".")
    if unit in ("MM",) or (metric and unit not in ('"', "IN", "INCH")):
        return mm(value)
    if unit in ("FT", "'", "FOOT", "FEET"):
        return inches(str(Fraction(value) * 12) if "-" not in value else value)
    return inches(value)


UNIT = r"(?:\s*(\"|MM\b|IN\b\.?|INCH\b|FT\b|FEET\b|FOOT\b|'))?"
LONG = r"(?:\s*(?:LG|LONG|LENGTH|OAL|L)\b)?"


def thread(text: str, facts: Facts, family: str) -> str:
    """Diameter, pitch and length of a fastener."""

    if m := re.search(r"(?<![\d/.-])(\d{1,2})\s*(?:TPI|THREADS? PER INCH|THREADS?/INCH)(?![A-Z])", text):
        facts["pitch"] = m[1]
        text = text[: m.start()] + USED + text[m.end():]
    if family != "nut":  # a length that is called one, before anything else is taken for it
        for p in (rf"(?<![A-Z0-9])(?:LENGTH|LGTH)\s*(?:OF\s*|=\s*)?({NUM}){UNIT}(?![\d/])", rf"(?<![A-Z0-9/.#-])({NUM}){UNIT}\s*(?:LG|LONG|LENGTH|OAL)\b"):
            if m := re.search(p, text):
                try:
                    facts["length"] = _length(m[1], m[2], bool(re.search(r"(?<![A-Z0-9])M\s?\d", text)))
                except (ValueError, ZeroDivisionError):
                    continue
                text = text[: m.start()] + USED + text[m.end():]
                break

    def metric(m: re.Match[str]) -> str:
        size = f"{float(m[1]):g}"
        if size not in METRIC:
            return m[0]
        rest = [x for x in (m[2], m[4]) if x]
        facts["size"] = f"M{size}"
        if rest and float(rest[0]) in METRIC[size]:  # also as "M8 x 1.25 mm": no bolt is that short
            facts["pitch"] = f"{float(rest.pop(0)):g}"
        elif len(rest) == 2:  # M8 x 3 x 20: a pitch this size does not have
            return m[0]
        if rest:
            unit = m[5] if len(rest) == 1 and m[4] else m[3]
            facts["length"] = _length(rest[0], unit, True)
        return USED

    text, n = re.subn(rf"(?<![A-Z0-9/.])M\s?(\d{{1,2}}(?:\.\d)?)(?:(?:\s*[X*-]\s*|\s+(?=[0-4]\.\d))(\d{{1,4}}(?:\.\d+)?)(?!/){UNIT})?(?:\s*[X*]\s*(\d{{1,4}}(?:\.\d+)?)(?!/){UNIT}{LONG})?(?![\d.])", metric, text, count=1)
    if "size" in facts:
        if "length" not in facts:
            text = _alone(text, facts, True, family)
        return text

    size = r"(#?\d{1,2}-\d/\d{1,2}|#?\d{1,2}/\d{1,2}|#?\d{1,2}|0?\.\d{2,4})\"?"
    for m in re.finditer(rf"(?<![A-Z0-9/.#-]){size}\s*(?:-\s*|\s)(\d{{1,2}}(?:\.5)?)(?![\d/.]|-\d)(?:\s*(?:UNC|UNF|UNRC|NC|NF|UN)(?:-?[23][AB])?\b)?", text):
        s = _inch_size(m[1])
        if s and float(m[2]) in INCH[s]:
            facts["size"], facts["pitch"] = s, f"{float(m[2]):g}"
            text = text[: m.start()] + USED + text[m.end():]
            break
    else:
        for m in re.finditer(rf"(?<![A-Z0-9/.#-])(#\d{{1,2}}|{NUM})(?![\d/.-])\"?(?=\s*[X*]\s*[\d.]|\s|$|-?UN)", text):
            s = _inch_size(m[1])
            if s and (not s.startswith("#") or m[1].startswith("#") or re.match(r"\s*[X*]", text[m.end():])):
                facts["size"] = s
                text = text[: m.start()] + USED + text[m.end():]
                break
    if "size" in facts and "length" not in facts:
        text = _alone(text, facts, False, family)
    return text


def _alone(text: str, facts: Facts, metric: bool, family: str) -> str:
    """The length, when it stands after the thread or has a unit of its own."""
    if family == "nut":
        return text
    for p in (rf"¦\s*(?:UNC|UNF|RH|LH|THD|THRD)?\s*[X*]\s*({NUM}){UNIT}{LONG}(?![\d/])", rf"¦\s*({NUM}){UNIT}{LONG}(?![\d/A-Z.#%-])", rf"(?<![A-Z0-9/.-])({NUM})\s*(\"|MM\b|IN\b|INCH\b|FT\b|FEET\b|FOOT\b|'){LONG}", rf"(?<![A-Z0-9/.-])({NUM})()\s*(?:LG|LONG)\b"):
        m = re.search(p, text)
        if m and not metric and not m[2] and re.fullmatch(r"\d{3,}", m[1]):  # 1/4-20 316 SS: the steel, not a length
            continue
        if m:
            try:
                facts["length"] = _length(m[1], m[2], metric)
            except (ValueError, ZeroDivisionError):
                continue
            return text[: m.start(1)] + USED + text[m.end():]
    return text


def washer(text: str, facts: Facts, family: str) -> str:
    m = re.search(r"(?<![A-Z0-9/.-])M\s?(\d{1,2})(?![\d/])(?:\s*X\s*(\d{1,3})(?:\s*MM)?(?![\d/]))?", text)
    if m and m[1] in METRIC:
        facts["size"] = f"M{m[1]}"
        if m[2]:
            facts["outside"] = mm(m[2])
        return text[: m.start()] + USED + text[m.end():]
    for m in re.finditer(rf"(?<![A-Z0-9/.-])(#\d{{1,2}}|{NUM})(?![\d/.-])\"?(?:\s*(?:IN|ID)\b)?(?:\s*X\s*({NUM})(?![\d/])\"?(?:\s*(?:IN|OD)\b)?)?", text):
        s = _inch_size(m[1])
        if s:
            facts["size"] = s
            if m[2]:
                facts["outside"] = inches(m[2])
            return text[: m.start()] + USED + text[m.end():]
    return text


# ------------------------------------------------------------------ bearings

DEEP = {  # outside diameter and width by series and bore code
    "60": ((26, 8), (28, 8), (32, 9), (35, 10), (42, 12), (47, 12), (55, 13), (62, 14), (68, 15), (75, 16), (80, 16), (90, 18), (95, 18), (100, 18), (110, 20), (115, 20), (125, 22), (130, 22), (140, 24), (145, 24), (150, 24)),
    "62": ((30, 9), (32, 10), (35, 11), (40, 12), (47, 14), (52, 15), (62, 16), (72, 17), (80, 18), (85, 19), (90, 20), (100, 21), (110, 22), (120, 23), (125, 24), (130, 25), (140, 26), (150, 28), (160, 30), (170, 32), (180, 34)),
    "63": ((35, 11), (37, 12), (42, 13), (47, 14), (52, 15), (62, 17), (72, 19), (80, 21), (90, 23), (100, 25), (110, 27), (120, 29), (130, 31), (140, 33), (150, 35), (160, 37), (170, 39), (180, 41), (190, 43), (200, 45), (215, 47)),
}
SMALL = {"607": (7, 19, 6), "608": (8, 22, 7), "609": (9, 24, 7), "623": (3, 10, 4), "624": (4, 13, 5), "625": (5, 16, 5), "626": (6, 19, 6), "627": (7, 22, 7), "629": (9, 26, 8)}
SEALS = {**dict.fromkeys(("2RS", "2RS1", "2RSH", "2RSR", "2RS2", "RS2", "DDU", "LLU", "2NSE", "2NSL", "DD", "2RSZ"), "sealed"), **dict.fromkeys(("ZZ", "2Z", "ZZE", "2ZR", "ZZC", "ZZN"), "shielded"),
         **dict.fromkeys(("VV", "LLB", "2RZ", "2RSL"), "non-contact seals"), **dict.fromkeys(("RS", "RS1", "RSH", "DU", "LU"), "one seal"), **dict.fromkeys(("Z", "ZE"), "one shield")}
BEARING = r"(?<![A-Z0-9/.-])(?:(?:NO\.?|#)\s*)?(NUP|NU|NJ|N|HM|LM|JL|L)?\s?(6(?:07|08|09|2[345679])|6[0-4]\d{2}|16\d{3}|6[89]\d{2}|7[023]\d{2}|2[123]\d{3}|3[0-3]\d{3}|5[1-4]\d{3}|1[23]\d{2}|2\d{2,3}|3\d{2})(?!\d)"
SUFFIX = r"\s*[-/ ]?\s*(2RSH|2RSR|2RSZ|2RSL|2RS1|2RS2|2RS|RS2|RSH|RS1|RS|DDU|DD|DU|LLU|LLB|LU|2NSE|2NSL|ZZE|ZZC(?!\d)|ZZN|ZZ|2ZR|2Z|2RZ|VV|ZE|Z(?![A-Z])|C[234](?!\d)|CN(?![A-Z])|CM(?![A-Z])|NR(?![A-Z])|K(?![A-Z0-9])|W33)"


def bore_of(code: str) -> float:
    n = int(code)
    return {0: 10, 1: 12, 2: 15, 3: 17}.get(n, n * 5)


def bearing(text: str, facts: Facts, family: str) -> str:
    # 25 x 52 x 15
    m = re.search(r"(?<![A-Z0-9/.-])(\d{1,3}(?:\.\d+)?)\s*(?:MM)?\s*(?:ID|BORE)?\s*X\s*(\d{2,3}(?:\.\d+)?)\s*(?:MM)?\s*(?:OD)?\s*X\s*(\d{1,3}(?:\.\d+)?)\s*(?:MM\b)?\s*(?:W\b|WIDE\b)?(?![\d/])", text)
    if m:
        facts.update(bore=mm(m[1]), od=mm(m[2]), width=mm(m[3]))
        text = text[: m.start()] + USED + text[m.end():]
    for key, word in (("bore", r"(?:BORE|ID|I\.D\.|SHAFT)"), ("od", r"(?:OD|O\.D\.|OUTSIDE DIAMETER|OUTER DIAMETER|OUTSIDE)"), ("width", r"(?:WIDE|WIDTH|THICK|W)")):
        m = re.search(rf"(?<![A-Z0-9/.-])(\d{{1,3}}(?:\.\d+)?)\s*(?:MM)?\s*{word}(?![A-Z0-9])", text) or re.search(rf"(?<![A-Z0-9]){word}\s*(?:OF\s*)?(\d{{1,3}}(?:\.\d+)?)\s*(?:MM\b|(?=[\s,¦]|$))", text)
        if m and key not in facts:
            facts[key] = mm(m[1])
            text = text[: m.start()] + USED + text[m.end():]
    m = re.search(BEARING, text)
    if not m:
        return text
    pre, num, end = m[1] or "", m[2], m.end()
    if not pre and re.fullmatch(r"[23]\d{2}", num):  # 205 alone is too little to be sure
        return text
    found: list[str] = []
    while s := re.match(SUFFIX, text[end:]):
        found.append(s[1])
        end += s.end()
    if re.match(r"[A-Z0-9]", text[end:]):  # something is attached that is not understood: leave it to be reported
        tail = re.match(r"[A-Z0-9/-]+", text[end:])
        assert tail
        if not found and not pre and len(tail[0]) > 6:
            return text
        if tail[0] != "X" or num[0] != "3":  # 32008X is the ISO form of a taper bearing
            text = f"{text[:end]} SUFFIX-{tail[0]} {text[end + tail.end():]}"
        else:
            end += 1
    facts["number"] = pre + num
    for s in found:
        if s in SEALS:
            facts["seal"] = SEALS[s]
        elif s in ("C2", "C3", "C4", "CM"):
            facts["clearance"] = s
        elif s == "CN":
            facts["clearance"] = "normal"
        elif s == "NR":
            facts["snap_ring"] = "yes"
        elif s == "K":
            facts["tapered_bore"] = "yes"
    text = text[: m.start()] + USED + text[end:]
    if num in SMALL and not pre:
        dims, kind = SMALL[num], "deep groove ball bearing"
    else:
        series, code = num[:2], num[-2:]
        table = DEEP.get(series) if len(num) == 4 and not pre else None
        dims = (bore_of(code), *table[int(code)]) if table and int(code) < len(table) else None  # type: ignore[assignment]
        kind = ("cylindrical roller bearing" if pre in ("NUP", "NU", "NJ", "N") else "" if pre else "deep groove ball bearing" if num[0] == "6" or num.startswith("16") else "angular contact bearing" if num[0] == "7" else
                "spherical roller bearing" if re.fullmatch(r"2[123]\d{3}", num) else "tapered roller bearing" if re.fullmatch(r"3[0-3]\d{3}", num) else "")
        if not dims and kind and int(code) < 97:
            facts.setdefault("bore", mm(bore_of(code)))
    if dims:
        for k, v in zip(("bore", "od", "width"), dims):
            facts.setdefault(k, mm(v))
    if kind:
        facts.setdefault("kind", kind)
    return text


def mounted(text: str, facts: Facts, family: str) -> str:
    m = re.search(r"(?<![A-Z0-9/.-])(UCP|UCFL|UCF|UCFC|UCT)\s*-?\s*(2\d{2})(?:-(\d{1,2}))?(?![\d/])", text)
    if m:
        facts["number"] = m[1] + m[2]
        facts.setdefault("kind", {"UCP": "pillow block", "UCF": "4-bolt flange", "UCFL": "2-bolt flange"}.get(m[1], m[1]))
        facts["bore"] = inches(str(Fraction(int(m[3]), 16))) + " in" if m[3] else mm(bore_of(m[2][-2:]))
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(rf"(?<![A-Z0-9/.-])({NUM})\s*(\"|IN\b|INCH\b|MM\b)?\s*(?:BORE|SHAFT|DIA|ID)?(?![\d/A-Z])", text)
    if m and (m[2] or "/" in m[1] or "BORE" in m[0] or "SHAFT" in m[0] or facts.get("bore") == inches(m[1]) + " in"):
        said = mm(m[1]) if m[2] == "MM" else inches(m[1]) + " in"
        if facts.setdefault("bore", said) != said:
            return text  # the number and the shaft size disagree: leave it unread
        text = text[: m.start()] + USED + text[m.end():]
    return text


# ------------------------------------------------------------------ power transmission

VBELT = r"(?<![A-Z0-9/.-])(3VX|5VX|8VX|3V|5V|8V|AX|BX|CX|DX|SPA|SPB|SPC|SPZ|XPA|XPB|XPZ|3L|4L|5L|A|B|C|D)\s*-?\s*(\d{2,4})(?![\d./A-Z])"
TIMING_MM = r"(?<![A-Z0-9/.-])(\d{2,4})\s*[- ]?\s*(3M|5M|8M|14M|20M)\s*(?:GT2|GT3|GT|HTD)?\s*[- X]\s*(\d{1,3})(?:\s*MM)?(?![\dA-Z/])"
TIMING_IN = r"(?<![A-Z0-9/.-])(\d{2,4})\s*-?\s*(XXH|XH|XL|L|H)\s*-?\s*(\d{3})(?![\dA-Z/])"


def vbelt(text: str, facts: Facts, family: str) -> str:
    m = re.search(VBELT, text)
    if m:
        facts.update(section=m[1], belt_length=m[2], cogged="yes" if m[1].endswith("X") or m[1].startswith("XP") else "no")
        text = text[: m.start()] + USED + text[m.end():]
    return text


def timing(text: str, facts: Facts, family: str) -> str:
    profile = re.search(r"(?<![A-Z0-9])(?:\d{1,2}M)?(HTD|GT[23]?)(?![A-Z0-9])", text)
    m = re.search(TIMING_MM, text) or re.search(TIMING_IN, text)
    if m:
        mm_belt = m[2].endswith("M")
        facts["number"] = f"{m[1]}-{m[2]}-{int(m[3])}" if mm_belt else f"{m[1]}{m[2]}{m[3]}"
        text = text[: m.start()] + USED + text[m.end():]
        if mm_belt and profile:
            facts["profile"] = profile[1][:3].rstrip("23") if profile[1].startswith("GT") else "HTD"
    return text


CHAIN = r"(25|35|40|41|50|60|80|100|120|140|160|200|240)"


def chain(text: str, facts: Facts, family: str) -> str:
    m = re.search(r"(?<![A-Z0-9/.-])(\d{2})\s?B(?:\s*-\s*([123]))?(?![\dA-Z])", text)
    if m:
        facts["number"] = f"{m[1]}B"
    else:
        m = re.search(rf"(?<![A-Z0-9/.-])(?:#|NO\.?\s*|RS\s*-?|ANSI\s*)?{CHAIN}(H)?(?:\s*-\s*([1-6])(?=\D|$))?\s*(?:R(?=[\s¦]|$))?(SS|NP)?(?![\d/.A-Z\"'])", text)
        if m:
            facts["number"] = m[1]
            if m[2]:
                facts["heavy"] = "yes"
            if m[4]:
                facts.update({"material": "stainless"} if m[4] == "SS" else {"plating": "nickel"})
    if m:
        strands = m[2] if facts["number"].endswith("B") else m[3]
        if strands:
            facts["strands"] = strands
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(r"(?<![A-Z0-9/.-])(\d{1,3})\s*-?\s*(?:FT|FOOT|FEET|')(?![A-Z0-9])", text)
    if m:
        facts["length"] = f"{int(m[1])} ft"
        text = text[: m.start()] + USED + text[m.end():]
    return text


def sprocket(text: str, facts: Facts, family: str) -> str:
    m = re.search(rf"(?<![A-Z0-9/.-])H?{CHAIN}\s?(BS|B|A)\s?(\d{{1,3}})(H|F|HT)?(?![\d/])(?:\s*X\s*({NUM})(?![\d/])\"?)?", text)
    if m:
        facts.update(chain=m[1], hub=m[2][0], teeth=str(int(m[3])))
        if m[2] == "BS":
            facts["bored"] = "finished"
        if m[5]:
            facts.update(bore=inches(m[5]), bored="finished")
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(r"(?<![A-Z0-9/.-])(\d{1,3})\s*-?\s*(?:TOOTH|TEETH|T|TH)(?![A-Z0-9])", text)
    if m:
        facts.setdefault("teeth", str(int(m[1])))
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(rf"(?<![A-Z0-9/.-])(?:#|NO\.?\s*|RS)?{CHAIN}(?:\s*(?:CHAIN|PITCH|-?1(?=\s)))?(?![\d/.A-Z\"])", text) if "chain" not in facts else None
    if m:
        facts["chain"] = m[1]
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(rf"(?<![A-Z0-9/.-])({NUM})\s*(\"|IN\b|INCH\b)?\s*(BORE|FB|ID|FINISHED BORE)?(?![\d/A-Z])", text)
    if m and (m[2] or m[3] or "/" in m[1]) and "bore" not in facts:
        facts.update(bore=inches(m[1]), bored="finished")
        text = text[: m.start()] + USED + text[m.end():]
    if facts.get("bore"):
        text = re.sub(r"(?<![A-Z0-9])(?:FINISHED|FIN|BORED?)(?![A-Z0-9])", USED, text)
    return text


# ------------------------------------------------------------------ seals


def oring(text: str, facts: Facts, family: str) -> str:
    m = re.search(r"(?<![A-Z0-9/.-])(\d{1,3}(?:\.\d+)?)\s*(MM|\")?\s*(?:ID)?\s*X\s*(\d{1,2}(?:\.\d+)?)\s*(MM|\")?\s*(?:CS|C/S)?(?![\d/])", text)
    if m:
        inch = '"' in (m[2], m[4])
        facts["dimensions"] = f"{float(m[1]):g} x {float(m[3]):g} " + ("in" if inch else "mm")
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(r"(?<![A-Z0-9/.-])(\d{2})\s*(?:A\b|DURO(?:METER)?\b|SHORE\b|SH\b|D\b)", text)
    if m:
        facts["hardness"] = m[1]
        text = text[: m.start()] + USED + text[m.end():]
    m = re.search(r"(?<![A-Z0-9/.])(N|V|E|S)(70|75|90)-?(\d{3})(?!\d)", text)  # rubber, hardness, size in one number
    if m:
        facts.update(material={"N": "nitrile", "V": "viton", "E": "epdm", "S": "silicone"}[m[1]], hardness=m[2], number=f"-{m[3]}")
        return text[: m.start()] + USED + text[m.end():]
    if "dimensions" not in facts:
        m = re.search(r"(?<![A-Z0-9/.])(?:AS\s*-?\s*568[A-C]?\s*-?\s*|2-|-|#|DASH\s*(?:NO\.?|NUMBER|SIZE)?\s*-?)?([0-4]\d{2})(?![\dA-Z/.])", text)
        if m:
            facts["number"] = f"-{m[1]}"
            text = text[: m.start()] + USED + text[m.end():]
    m = re.search(r"(?<![A-Z0-9/.-])(70|75|80|90)(?![\d/A-Z.])", text)
    if m and "hardness" not in facts:
        facts["hardness"] = m[1]
        text = text[: m.start()] + USED + text[m.end():]
    return text


def oil_seal(text: str, facts: Facts, family: str) -> str:
    n = r"(\d{1,3}(?:\.\d+)?)\s*(?:MM)?"
    m = re.search(rf"(?<![A-Z0-9/.]){n}\s*(?:ID)?\s*[X*-]\s*{n}\s*(?:OD)?\s*[X*-]\s*{n}\s*(?:W\b|WIDE\b)?(?![\d/])", text)
    if m:
        facts["dimensions"] = "x".join(f"{float(m[i]):g}" for i in (1, 2, 3)) + " mm"
        text = text[: m.start()] + USED + text[m.end():]
    return text


# ------------------------------------------------------------------ pipe

PIPE = ("1/8", "1/4", "3/8", "1/2", "3/4", "1", "1-1/4", "1-1/2", "2", "2-1/2", "3", "4", "5", "6", "8", "10", "12")
PRESSURE = r"(?<![A-Z0-9/.-])(?:(?:CLASS|CL|CLS)\s*\.?\s*(\d{3,4})|(\d{3,4})\s*(#|LBS?\b\.?(?:\s*CLASS\b)?|(?:CLASS|CL)\b(?!\s*\.?\s*\d)|WOG\b|CWP\b|PSI\b|WSP\b))(?!\d)(?:\s*(?:WOG|CWP|PSI)\b)?"


def pressure(text: str, facts: Facts, family: str) -> str:
    m = re.search(PRESSURE, text)
    if m:
        unit = "WOG" if (m[3] or "") in ("WOG", "CWP", "PSI") else ""
        facts["pressure"] = (m[1] or m[2]) + (f" {unit}" if unit else "")
        text = text[: m.start()] + USED + text[m.end():]
    return text


def pipe(text: str, facts: Facts, family: str) -> str:
    """12IN LG on a nipple is its length, never its pipe size. The word itself has no other use here."""
    return re.sub(r"(?<![A-Z])(?:LG|LONG|LENGTH)(?![A-Z])", USED, _pipe(text, facts, family))


def _pipe(text: str, facts: Facts, family: str) -> str:
    text = pressure(text, facts, family)
    text = re.sub(r"(?<![A-Z])(?:NOMINAL(?: PIPE)?(?: SIZE)?|PIPE SIZE|NPS|DIAMETER|DIA)(?![A-Z])", " ", text)
    if facts.get("kind") == "nipple" and (m := re.search(rf"(?<![A-Z0-9/.-])({NUM})\s*(?:\"|IN\b|INCH\b)?\s*(?:LG|LONG|LENGTH)\b", text)):
        facts["length"] = inches(m[1])
        text = text[: m.start()] + USED + text[m.end():]
    if "elbow" in str(facts.get("kind")):  # the angle is part of the name and must not hide the size: STREET ELL 90 1/2
        text = re.sub(r"(?<![A-Z0-9/.-])(?:90|45)(?![\dA-Z/.-])", USED, text, count=1)
    m = re.search(rf"(?<![A-Z0-9/.-])({NUM})(?![\d/.-])\s*(?:\"|IN\b\.?|INCH\b|NPT\b)?(?:\s*X\s*(CLOSE\b|CL\b|{NUM})(?![\d/])\s*(?:\"|IN\b\.?|INCH\b)?(?:\s*(?:LG|LONG)\b)?)?(?:\s*X\s*({NUM})(?![\d/])\s*(?:\"|IN\b\.?|INCH\b)?)?", text)
    if not m:
        return text
    first = inches(m[1])
    if first not in PIPE:
        return text
    if facts.get("kind") == "nipple":
        facts["size"] = first
        if m[2] and not m[3] and "length" not in facts:
            facts["length"] = "close" if m[2] in ("CLOSE", "CL") else inches(m[2])
    else:
        sizes = [first] + [inches(x) for x in (m[2], m[3]) if x and x not in ("CLOSE", "CL")]
        facts["size"] = " x ".join(sizes) if len(set(sizes)) > 1 else first
    text = text[: m.start()] + USED + text[m.end():]
    if facts.get("kind") == "nipple" and "length" not in facts:
        m = re.search(rf"(?<![A-Z0-9/.-])({NUM})\s*(\"|IN\b|INCH\b)?\s*(LG|LONG)?(?![\d/A-Z#])", text)
        if m and (m[2] or m[3]):
            facts["length"] = inches(m[1])
            text = text[: m.start()] + USED + text[m.end():]
    return text


READERS: dict[str, Callable[[str, Facts, str], str]] = {
    "thread": thread, "washer size": washer, "bearing": bearing, "mounted bearing": mounted, "v-belt": vbelt, "timing belt": timing, "chain": chain, "sprocket": sprocket, "o-ring": oring, "oil seal": oil_seal, "pipe": pipe,
}
WORDS_FIRST = {"pipe"}  # families whose words contain bare numbers (SCH 40, 304) that would be taken for sizes

# A number that names its family by itself.
TELLS = [(r"(?<![A-Z0-9])UC(?:P|F|FL|FC|T)\s*-?\s*2\d{2}", "mounted bearing"), (TIMING_MM, "timing belt"), (rf"(?<![A-Z0-9/.-]){CHAIN}(?:BS|B)\d{{2,3}}(?!\d)", "sprocket"),
         (r"(?<![A-Z0-9/.-])(?:3VX|5VX|8VX|3V|5V|8V|AX|BX|CX)\s?-?\d{2,4}(?![\d./A-Z])", "v-belt"), (r"AS\s*-?568", "o-ring"),
         (r"(?<![A-Z0-9/.-])(?:6[0-3]\d{2}|6(?:0[789]|2[345679])|2[23]\d{3}|3[023]\d{3})\s*-?/?\s*(?:2RS\w?|DDU|LLU|ZZ|2Z|VV|LLB|C3|2NSE)(?:/?C3)?(?![A-Z0-9])", "bearing"),
         (r"(?<![A-Z0-9])(?:SKF|NSK|NTN|FAG|KOYO|NACHI|TIMKEN)(?![A-Z]).*?(?<![A-Z0-9/.-])(?:6[0-3]\d{2}|2[23]\d{3}|3[023]\d{3})(?!\d)", "bearing")]


# ------------------------------------------------------------------ what follows from what

GRADE = (r"(?<![A-Z0-9/.])(A2|A4)\s*-\s*(50|70|80)(?!\d)", r"(?<![A-Z0-9/.])(?:GRADE|GRD|GRDE|GR|G|CLASS|CLS|CL|PC)\s*\.?\s*-?\s*(12\.9|10\.9|9\.8|8\.8|5\.8|4\.8|4\.6|B7M?|B8M?|B16|2H|10|12|2|5|8|A|C)(?![\dA-Z])(?!\.\d)", r"(?<![A-Z0-9/.X-])(12\.9|10\.9|8\.8)(?![\d.])",
         r"(?<![A-Z0-9/.])(?:A193\s*-?)?(B7|B8M?|2H)(?![\dA-Z])")


def grade(text: str, facts: Facts) -> str:
    for i, p in enumerate(GRADE):
        m = re.search(p, text)
        if m:
            if i == 0:
                facts.update(material="stainless", alloy={"A2": "304", "A4": "316"}[m[1]])
            else:
                facts["grade"] = m[1]
            return text[: m.start()] + USED + text[m.end():]
    return text


def derive(family: str, f: Facts) -> None:
    """Facts that follow from others by standard, for requests and records alike."""
    if family in ("screw", "nut", "washer", "rod"):
        size = f.get("size")
        if f.get("pitch") in ("coarse", "fine") and size:
            which = int(f["pitch"] == "fine")
            f["pitch"] = metric_pitch(size[1:], which) if size.startswith("M") else f"{INCH[size][which]:g}"
        elif size and size.startswith("M") and family != "washer" and not f.get("pitch"):
            f["pitch"] = metric_pitch(size[1:])  # ISO 261: no pitch written means coarse
        if family == "washer" or (f.get("pitch") in ("coarse", "fine") and not size):
            f.pop("pitch", None)
        if f.get("head") and f.get("kind") == f"{f['head']} head cap screw":  # flat head, said twice
            del f["head"]
        if f.get("grade") in ("2", "5", "8", "8.8", "10.9", "9.8", "4.6", "4.8", "5.8", "10", "2H", "C", "A") or f.get("finish") in ("zinc", "yellow zinc", "hot-dip galvanized") or f.get("hardened"):
            f.setdefault("material", "steel")
        if f.get("grade") in ("12.9", "B7"):
            f["material"] = "alloy steel"
        if f.get("material") == "stainless" and f.get("finish") == "plain":
            del f["finish"]
    if family == "o-ring" and f.get("dimensions"):
        f.pop("number", None)
