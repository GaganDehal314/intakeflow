"""A made-up distributor: about 3,500 items, customers, suppliers, prices, purchases and stock.

The item texts are written the way ERP records look after twenty years and several typists: three styles, abbreviations
that differ from one to the next, some items entered twice, some discontinued. Everything is generated from a fixed
seed, so tests and demos always see the same company. No name, number or price belongs to a real company; the bearing and
belt makers are real because customers ask for them by name.

`Item.plain` says in plain words what the item is. The matcher never sees it; tests use it as the truth.
"""

from __future__ import annotations

import csv
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SEED = 20261226


@dataclass
class Item:
    plain: str
    group: str
    styles: tuple[str, ...]  # the same item as three typists would enter it
    price: float  # list price for `per` pieces
    per: int = 1
    brand: str = ""
    maker_number: str = ""
    box: int = 0
    case: int = 0
    uom: str = "EA"
    lead: int = 7
    parts: dict[str, str] = field(default_factory=dict)  # the characteristics, in plain words
    number: str = ""
    description: str = ""


UNC = {"1/4": 20, "5/16": 18, "3/8": 16, "7/16": 14, "1/2": 13, "5/8": 11, "3/4": 10, "7/8": 9, "1": 8}
UNF = {"1/4": 28, "5/16": 24, "3/8": 24, "7/16": 20, "1/2": 20, "5/8": 18, "3/4": 16}
COARSE = {"5": "0.8", "6": "1", "8": "1.25", "10": "1.5", "12": "1.75", "16": "2", "20": "2.5"}
DEC = {"1/4": .25, "5/16": .3125, "3/8": .375, "7/16": .4375, "1/2": .5, "5/8": .625, "3/4": .75, "7/8": .875, "1": 1.0}


def frac(s: str) -> float:
    return sum((int(a) / int(b) if (b := (p.split("/") + ["1"])[1]) else 0) for p in s.split("-") if (a := p.split("/")[0]))


def bolts() -> Iterator[Item]:
    lengths = ["1/2", "5/8", "3/4", "1", "1-1/4", "1-1/2", "1-3/4", "2", "2-1/4", "2-1/2", "3", "3-1/2", "4", "5", "6"]
    look = {
        ("grade 5", "zinc plated"): (("GR5 ZP", "GRADE 5, ZINC", "Gr 5 Zinc Plated"), 1.0), ("grade 8", "yellow zinc plated"): (("GR8 YZ", "GRADE 8, YELLOW ZINC", "Gr 8 Yellow Zinc"), 1.5),
        ("18-8 stainless steel", ""): (("18-8 SS", "STAINLESS 18-8", "18-8 Stainless"), 3.2), ("316 stainless steel", ""): (("316SS", "STAINLESS 316", "316 Stainless"), 5.0), ("grade 5", "plain finish"): (("GR5 PLN", "GRADE 5, PLAIN", "Gr 5 Plain"), 0.9),
    }
    for (grade, finish), (words, factor) in look.items():
        for d, tpi in UNC.items():
            for ln in lengths:
                if frac(ln) < DEC[d] * 1.3 or frac(ln) > DEC[d] * 14 or ("316" in grade and DEC[d] > .75) or (finish.startswith("plain") and DEC[d] > .5):
                    continue
                for tp, thread in ((tpi, "coarse"), (UNF.get(d), "fine")):
                    if tp is None or (thread == "fine" and not (grade == "grade 8" and frac(ln) <= 3)):
                        continue
                    p = round((DEC[d] ** 2 * (frac(ln) + 1) * 42 + 4) * factor, 2)
                    yield Item(f"hex cap screw, {d}-{tp} thread, {ln} inch long, {grade}{', ' + finish if finish else ''}", "bolt",
                               (f"HHCS {d}-{tp}X{ln} {words[0]}", f"SCREW, CAP, HEX HD, {d}-{tp} X {ln}, {words[1]}", f"Hex Cap Screw {d}-{tp} x {ln} {words[2]}"), p, 100, box=100 if DEC[d] < .5 else 50 if DEC[d] < .75 else 25,
                               parts={"diameter": d, "length": f"{ln} inch", "grade or material": grade, "finish": finish})
    metric = {("class 8.8", "zinc plated"): (("8.8 ZP", "CL 8.8, ZINC", "Class 8.8 Zinc Plated"), 1.1), ("class 10.9", "plain finish"): (("10.9 PLN", "CL 10.9, PLAIN", "Class 10.9 Plain"), 1.3),
              ("A2 stainless steel", ""): (("A2 SS", "STAINLESS A2", "A2 Stainless"), 3.0), ("A4 stainless steel", ""): (("A4 SS", "STAINLESS A4", "A4 Stainless"), 4.6)}
    for (grade, finish), (words, factor) in metric.items():
        for d, pitch in COARSE.items():
            for ln in (12, 16, 20, 25, 30, 35, 40, 50, 60, 80, 100):
                if ln < int(d) * 1.4 or ln > int(d) * 10 or (grade.startswith("A4") and int(d) > 12):
                    continue
                p = round(((int(d) / 25.4) ** 2 * (ln / 25.4 + 1) * 45 + 5) * factor, 2)
                yield Item(f"hex cap screw, M{d}-{pitch} thread, {ln} mm long, {grade}{', ' + finish if finish else ''}", "bolt",
                           (f"HHCS M{d}-{pitch}X{ln} {words[0]}", f"SCREW, CAP, HEX HD, M{d}-{pitch} X {ln}, {words[1]}", f"Hex Cap Screw M{d}-{pitch} x {ln}mm {words[2]}"), p, 100, box=100 if int(d) < 12 else 50,
                           parts={"diameter": f"M{d}", "length": f"{ln} mm", "grade or material": grade, "finish": finish})


def socket() -> Iterator[Item]:
    kinds = {"socket head cap screw": (("SHCS", "SCREW, CAP, SOCKET HD", "Socket Head Cap Screw"), 1.0), "button head socket cap screw": (("BHCS", "SCREW, CAP, BUTTON HD", "Button Head Socket Cap Screw"), 1.2),
             "flat head socket cap screw": (("FHCS", "SCREW, CAP, FLAT HD SOCKET", "Flat Head Socket Cap Screw"), 1.25)}
    mats = {"alloy steel, black oxide": (("ALLOY BLK OX", "ALLOY, BLACK OXIDE", "Alloy Steel Black Oxide"), 1.0), "18-8 stainless steel": (("18-8 SS", "STAINLESS 18-8", "18-8 Stainless"), 2.2)}
    numbered = {"#8": 32, "#10": 24}
    for kind, (k, kf) in kinds.items():
        for mat, (m, mf) in mats.items():
            for d, tpi in [*numbered.items(), *list(UNC.items())[:7]]:
                size = DEC.get(d, .17)
                for ln in ("3/8", "1/2", "5/8", "3/4", "1", "1-1/4", "1-1/2", "2", "2-1/2", "3"):
                    if frac(ln) < size * 1.4 or frac(ln) > size * 9 or (kind != "socket head cap screw" and size > .5):
                        continue
                    p = round((size ** 2 * (frac(ln) + 1) * 80 + 8) * kf * mf, 2)
                    yield Item(f"{kind}, {d}-{tpi} thread, {ln} inch long, {mat}", "socket screw", (f"{k[0]} {d}-{tpi}X{ln} {m[0]}", f"{k[1]}, {d}-{tpi} X {ln}, {m[1]}", f"{k[2]} {d}-{tpi} x {ln} {m[2]}"), p, 100, box=100,
                               parts={"diameter": d, "length": f"{ln} inch", "grade or material": mat})
    for d, pitch in [("4", "0.7"), *COARSE.items()]:
        for ln in (8, 10, 12, 16, 20, 25, 30, 40, 50, 60):
            if ln < int(d) * 1.3 or ln > int(d) * 8 or d == "20":
                continue
            p = round((int(d) / 25.4) ** 2 * (ln / 25.4 + 1) * 90 + 9, 2)
            yield Item(f"socket head cap screw, M{d}-{pitch} thread, {ln} mm long, class 12.9 alloy steel, black oxide", "socket screw",
                       (f"SHCS M{d}-{pitch}X{ln} 12.9 BLK OX", f"SCREW, CAP, SOCKET HD, M{d}-{pitch} X {ln}, CL 12.9, BLACK OXIDE", f"Socket Head Cap Screw M{d}-{pitch} x {ln}mm 12.9 Black Oxide"), p, 100, box=100,
                       parts={"diameter": f"M{d}", "length": f"{ln} mm"})
    for d, tpi in [("#10", 24), *list(UNC.items())[:5]]:
        for ln in ("1/4", "3/8", "1/2", "3/4", "1"):
            p = round(DEC.get(d, .19) * 30 * (frac(ln) + .5) + 5, 2)
            yield Item(f"socket set screw, cup point, {d}-{tpi} thread, {ln} inch long, alloy steel, black oxide", "socket screw",
                       (f"SSS CUP PT {d}-{tpi}X{ln} ALLOY BLK OX", f"SCREW, SET, SOCKET, CUP POINT, {d}-{tpi} X {ln}, ALLOY, BLACK OXIDE", f"Socket Set Screw Cup Point {d}-{tpi} x {ln} Alloy Black Oxide"), p, 100, box=100, parts={"diameter": d, "length": f"{ln} inch"})


def other_screws() -> Iterator[Item]:
    for kind, k in (("carriage bolt", ("CARR BOLT", "BOLT, CARRIAGE", "Carriage Bolt")), ("hex lag screw", ("LAG", "SCREW, LAG, HEX", "Hex Lag Screw"))):
        for fin, f, x in (("zinc plated", ("ZP", "ZINC", "Zinc Plated"), 1.0), ("hot-dip galvanized", ("HDG", "HOT DIP GALV", "Hot Dip Galvanized"), 1.5)):
            for d, tpi in list(UNC.items())[:5]:
                if d == "7/16":
                    continue
                for ln in ("1", "1-1/2", "2", "2-1/2", "3", "4", "6"):
                    size = f"{d}-{tpi}" if kind == "carriage bolt" else d
                    p = round((DEC[d] ** 2 * (frac(ln) + 1) * 38 + 5) * x, 2)
                    gr = "grade 2 steel, " if kind == "carriage bolt" else "steel, "
                    g = "GR2 " if kind == "carriage bolt" else ""
                    yield Item(f"{kind}, {size}{' thread' if kind == 'carriage bolt' else ' inch diameter'}, {ln} inch long, {gr}{fin}", "other screw",
                               (f"{k[0]} {size}X{ln} {g}{f[0]}", f"{k[1]}, {size} X {ln}, {g.replace('GR2', 'GRADE 2').strip() + ', ' if g else ''}{f[1]}", f"{k[2]} {size} x {ln} {g.replace('GR2', 'Gr 2')}{f[2]}"), p, 100, box=100,
                               parts={"diameter": d, "length": f"{ln} inch", "finish": fin})
    for head, h in (("pan", ("PAN HD", "PAN", "Pan Head")), ("flat", ("FLT HD", "FLAT", "Flat Head"))):
        for mat, m, x in (("steel, zinc plated", ("ZP", "ZINC", "Zinc Plated"), 1.0), ("18-8 stainless steel", ("18-8 SS", "STAINLESS 18-8", "18-8 Stainless"), 2.0)):
            for d in ("#6-32", "#8-32", "#10-24", "#10-32", "1/4-20"):
                for ln in ("1/4", "3/8", "1/2", "3/4", "1", "1-1/2", "2"):
                    p = round((3 + frac(ln) * 3 + (2 if d[0] != "#" else 0)) * x, 2)
                    yield Item(f"machine screw, {head} head, phillips drive, {d} thread, {ln} inch long, {mat}", "other screw",
                               (f"MACH SCR {h[0]} PHIL {d}X{ln} {m[0]}", f"SCREW, MACHINE, {h[1]} HD, PHILLIPS, {d} X {ln}, {m[1]}", f"Machine Screw {h[2]} Phillips {d} x {ln} {m[2]}"), p, 100, box=100, parts={"diameter": d, "length": f"{ln} inch", "head": head, "grade or material": mat})
            for d in ("#6", "#8", "#10", "#12"):
                for ln in ("1/2", "3/4", "1", "1-1/2"):
                    p = round((3 + frac(ln) * 2.4) * x, 2)
                    yield Item(f"sheet metal screw, {head} head, phillips drive, {d} size, {ln} inch long, {mat}", "other screw",
                               (f"SMS {h[0]} PHIL {d}X{ln} {m[0]}", f"SCREW, SHEET METAL, {h[1]} HD, PHILLIPS, {d} X {ln}, {m[1]}", f"Sheet Metal Screw {h[2]} Phillips {d} x {ln} {m[2]}"), p, 100, box=100, parts={"diameter": d, "length": f"{ln} inch", "head": head, "grade or material": mat})
    for d in ("#8", "#10", "#12", "1/4"):
        for ln in ("1/2", "3/4", "1", "1-1/2", "2"):
            yield Item(f"self-drilling screw, hex washer head, {d} size, {ln} inch long, steel, zinc plated", "other screw",
                       (f"SELF DRILL SCR HWH {d}X{ln} ZP", f"SCREW, SELF DRILLING, HEX WASHER HD, {d} X {ln}, ZINC", f"Self Drilling Screw Hex Washer Head {d} x {ln} Zinc Plated"), round(5 + frac(ln) * 4, 2), 100, box=100, parts={"diameter": d, "length": f"{ln} inch"})


def nuts() -> Iterator[Item]:
    mats = {"grade 5, zinc plated": (("GR5 ZP", "GRADE 5, ZINC", "Gr 5 Zinc Plated"), 1.0), "grade 8, yellow zinc plated": (("GR8 YZ", "GRADE 8, YELLOW ZINC", "Gr 8 Yellow Zinc"), 1.5), "18-8 stainless steel": (("18-8 SS", "STAINLESS 18-8", "18-8 Stainless"), 3.0),
            "316 stainless steel": (("316SS", "STAINLESS 316", "316 Stainless"), 5.0)}
    kinds = {"hex nut": (("NUT HEX FIN", "NUT, HEX", "Hex Nut"), 1.0), "nylon insert lock nut": (("NUT NYL INS LOCK", "NUT, LOCK, NYLON INSERT", "Nylon Insert Lock Nut"), 1.6), "hex jam nut": (("NUT JAM", "NUT, HEX JAM", "Hex Jam Nut"), .9)}
    for kind, (k, kf) in kinds.items():
        for mat, (m, mf) in mats.items():
            for d, tpi in UNC.items():
                for tp in {tpi, UNF.get(d) if kind == "hex nut" and "grade 8" in mat else None} - {None}:
                    yield Item(f"{kind}, {d}-{tp} thread, {mat}", "nut", (f"{k[0]} {d}-{tp} {m[0]}", f"{k[1]}, {d}-{tp}, {m[1]}", f"{k[2]} {d}-{tp} {m[2]}"), round((DEC[d] ** 2 * 30 + 2) * kf * mf, 2), 100, box=100,
                               parts={"diameter": d, "grade or material": mat})
        for mat, m, x in (("class 8, zinc plated", ("CL8 ZP", "CL 8, ZINC", "Class 8 Zinc Plated"), 1.1), ("A2 stainless steel", ("A2 SS", "STAINLESS A2", "A2 Stainless"), 2.8)):
            for d, pitch in COARSE.items():
                yield Item(f"{kind}, M{d}-{pitch} thread, {mat}", "nut", (f"{k[0]} M{d}-{pitch} {m[0]}", f"{k[1]}, M{d}-{pitch}, {m[1]}", f"{k[2]} M{d}-{pitch} {m[2]}"), round(((int(d) / 25.4) ** 2 * 32 + 2) * kf * x, 2), 100, box=100,
                           parts={"diameter": f"M{d}", "grade or material": mat})
    for d, tpi in UNC.items():
        yield Item(f"heavy hex nut, {d}-{tpi} thread, grade 2H, plain finish", "nut", (f"NUT HVY HEX {d}-{tpi} 2H PLN", f"NUT, HEAVY HEX, {d}-{tpi}, 2H, PLAIN", f"Heavy Hex Nut {d}-{tpi} 2H Plain"), round(DEC[d] ** 2 * 70 + 4, 2), 100, box=50, parts={"diameter": d})
        yield Item(f"coupling nut, {d}-{tpi} thread, steel, zinc plated", "nut", (f"NUT CPLG {d}-{tpi} ZP", f"NUT, COUPLING, {d}-{tpi}, ZINC", f"Coupling Nut {d}-{tpi} Zinc Plated"), round(DEC[d] ** 2 * 200 + 20, 2), 100, box=25, parts={"diameter": d})


def washers() -> Iterator[Item]:
    mats = {"steel, zinc plated": (("ZP", "ZINC", "Zinc Plated"), 1.0), "18-8 stainless steel": (("18-8 SS", "STAINLESS 18-8", "18-8 Stainless"), 2.6), "316 stainless steel": (("316SS", "STAINLESS 316", "316 Stainless"), 4.4), "steel, hot-dip galvanized": (("HDG", "HOT DIP GALV", "Hot Dip Galvanized"), 1.5)}
    for mat, (m, x) in mats.items():
        for d in UNC:
            base = (DEC[d] ** 2 * 10 + 1) * x
            for pat in ("USS", "SAE") if "zinc" in mat else ("USS",) if "galv" in mat else ("",):
                yield Item(f"flat washer, {d} inch{', ' + pat + ' pattern' if pat else ''}, {mat}", "washer", (" ".join(f"WASHER FLAT {pat} {d} {m[0]}".split()), f"WASHER, FLAT, {pat + ', ' if pat else ''}{d}, {m[1]}", " ".join(f"Flat Washer {d} {pat} {m[2]}".split())), round(base, 2), 100, box=100,
                           parts={"diameter": d, "grade or material": mat, **({"pattern": pat} if pat else {})})
            yield Item(f"split lock washer, {d} inch, {mat}", "washer", (f"WASHER LOCK SPLIT {d} {m[0]}", f"WASHER, LOCK, SPLIT, {d}, {m[1]}", f"Split Lock Washer {d} {m[2]}"), round(base * .7, 2), 100, box=100, parts={"diameter": d, "grade or material": mat})
    for mat, (m, x) in list(mats.items())[:2]:
        for d, od in (("1/4", "1"), ("1/4", "1-1/4"), ("5/16", "1-1/4"), ("5/16", "1-1/2"), ("3/8", "1-1/2"), ("1/2", "2")):
            yield Item(f"fender washer, {d} inch hole, {od} inch outside diameter, {mat}", "washer", (f"WASHER FENDER {d}X{od} {m[0]}", f"WASHER, FENDER, {d} X {od}, {m[1]}", f"Fender Washer {d} x {od} {m[2]}"), round(8 * x * frac(od), 2), 100, box=100,
                       parts={"diameter": d, "outside diameter": od, "grade or material": mat})
        for d in COARSE:
            name = ("zinc plated", "A2 stainless steel")["18-8" in mat]
            mm = m if "18-8" not in mat else ("A2 SS", "STAINLESS A2", "A2 Stainless")
            yield Item(f"flat washer, M{d}, {name}", "washer", (f"WASHER FLAT M{d} {mm[0]}", f"WASHER, FLAT, M{d}, {mm[1]}", f"Flat Washer M{d} {mm[2]}"), round(int(d) * .4 * x + 1, 2), 100, box=100, parts={"diameter": f"M{d}", "grade or material": name})


def rods() -> Iterator[Item]:
    for mat, m, x in (("low carbon steel, zinc plated", ("ZP", "ZINC", "Zinc Plated"), 1.0), ("low carbon steel, plain finish", ("PLN", "PLAIN", "Plain"), .9), ("18-8 stainless steel", ("18-8 SS", "STAINLESS 18-8", "18-8 Stainless"), 4.0), ("grade B7 alloy steel, plain finish", ("B7 PLN", "B7, PLAIN", "B7 Plain"), 2.6)):
        for d, tpi in UNC.items():
            for ln in (3, 6, 12):
                if ln == 6 and "zinc" not in mat or ln == 12 and "stainless" in mat:
                    continue
                yield Item(f"threaded rod, {d}-{tpi} thread, {ln} feet long, {mat}", "rod", (f"ALL THRD ROD {d}-{tpi}X{ln}FT {m[0]}".replace("ALL THRD", "ALL-THREAD"), f"ROD, THREADED, {d}-{tpi} X {ln} FT, {m[1]}", f"Threaded Rod {d}-{tpi} x {ln}' {m[2]}"), round((DEC[d] ** 2 * 9 + .8) * ln * x / 3, 2), 1,
                           parts={"diameter": d, "length": f"{ln} feet", "grade or material": mat})


BEARING_PRICE = {"60": 4.0, "62": 4.6, "63": 6.4}


def bearings() -> Iterator[Item]:
    seal = {"SKF": {"open": "", "two metal shields": "-2Z", "two rubber seals": "-2RSH"}, "NSK": {"open": "", "two metal shields": "ZZ", "two rubber seals": "DDU"}, "NTN": {"open": "", "two metal shields": "ZZ", "two rubber seals": "LLU"}}
    for s, base in BEARING_PRICE.items():
        for b in range(0, 13):
            n = f"{s}{b:02d}"
            for brand in ("SKF", "NSK", "NTN"):
                for sl, suffix in seal[brand].items():
                    for c3 in (False, True):
                        if (brand == "NTN" and b % 2) or (sl == "open" and c3) or (brand == "NSK" and c3 and b > 8):
                            continue
                        no = f"{n}{suffix}{'/C3' if c3 and brand == 'SKF' else 'C3' if c3 else ''}"
                        words = {"open": "OPEN", "two metal shields": "SHIELDED", "two rubber seals": "SEALED"}[sl]
                        yield Item(f"deep groove ball bearing {n}, {sl if sl != 'open' else 'open (no seals or shields)'}, {'C3 clearance' if c3 else 'normal clearance'}, made by {brand}", "bearing",
                                   (f"BRG {no}", f"BEARING, BALL, {no}", f"Ball Bearing {n} {words.title()}{' C3' if c3 else ''}"), round(base * (1 + b * .35) * {"SKF": 1.3, "NSK": 1.15, "NTN": 1.0}[brand] * (1.25 if sl != "open" else 1), 2), 1, brand, no, lead=5,
                                   parts={"number": n, "seal": sl, "clearance": "C3" if c3 else "normal", "maker": brand})
    for unit, name, k in (("UCP", "pillow block bearing", ("PILLOW BLOCK", "BEARING, PILLOW BLOCK", "Pillow Block Bearing")), ("UCF", "four-bolt flange bearing", ("4-BOLT FLANGE BRG", "BEARING, FLANGE, 4 BOLT", "4-Bolt Flange Bearing"))):
        for no, bore in (("204-12", "3/4"), ("205-16", "1"), ("206-20", "1-1/4"), ("207-23", "1-7/16"), ("208-24", "1-1/2"), ("209-28", "1-3/4"), ("210-31", "1-15/16"), ("211-35", "2-3/16")):
            yield Item(f"{name}, {bore} inch bore, {unit}{no}", "bearing", (f"{k[0]} {unit}{no} {bore}", f"{k[1]}, {unit}{no}, {bore} BORE", f"{k[2]} {bore} Bore {unit}{no}"), round(18 + frac(bore) * 16, 2), 1, "FYH", f"{unit}{no}", lead=10, parts={"bore": bore, "type": name})


def belts() -> Iterator[Item]:
    for sec, x in (("A", 1.0), ("B", 1.4), ("C", 2.4), ("AX", 1.5), ("BX", 2.0)):
        for n in range(24, 125, 2):
            if (sec == "C" and n < 50) or (sec in ("AX", "BX") and n > 90) or (sec == "B" and n < 30):
                continue
            cog = sec.endswith("X")
            yield Item(f"{'cogged ' if cog else ''}V-belt, {sec} section, number {sec}{n}", "belt", (f"V-BELT {sec}{n}", f"BELT, V, {sec}{n}{', COGGED' if cog else ''}", f"V-Belt {sec}{n}{' Cogged' if cog else ''}"), round((4 + n * .11) * x, 2), 1, "GATES", f"{sec}{n}", lead=3, parts={"number": f"{sec}{n}"})
    for sec in ("3V", "5V"):
        for n in (250, 300, 355, 400, 450, 500, 560, 630, 710, 800, 900, 1000):
            if sec == "5V" and n < 500:
                continue
            yield Item(f"V-belt, narrow {sec} section, number {sec}{n}", "belt", (f"V-BELT {sec}{n}", f"BELT, V, {sec}{n}", f"V-Belt {sec}{n}"), round((7 + n * .015) * (2.2 if sec == "5V" else 1), 2), 1, "GATES", f"{sec}{n}", lead=3, parts={"number": f"{sec}{n}"})
    for n, prof in ((225, "L"), (270, "L"), (300, "L"), (345, "L"), (390, "L"), (420, "L"), (480, "L"), (300, "H"), (360, "H"), (420, "H"), (480, "H"), (540, "H"), (600, "H"), (750, "H")):
        for w in (("050", "075", "100") if prof == "L" else ("075", "100", "150", "200")):
            no = f"{n}{prof}{w}"
            yield Item(f"timing belt {no}", "belt", (f"TIMING BELT {no}", f"BELT, TIMING, {no}", f"Timing Belt {no}"), round(6 + n * .03 + int(w) * .06, 2), 1, "GATES", no, lead=5, parts={"number": no})


def chain() -> Iterator[Item]:
    for no, p in (("35", 28), ("40", 34), ("41", 32), ("50", 46), ("60", 64), ("80", 108), ("100", 165), ("40-2", 74), ("50-2", 98), ("60-2", 138)):
        st = "double strand " if no.endswith("-2") else ""
        yield Item(f"{st}roller chain, size {no}, 10 feet, carbon steel", "chain", (f"ROLLER CHAIN #{no} 10FT", f"CHAIN, ROLLER, {no}, 10 FT", f"Roller Chain #{no} 10' Box"), p, 1, "TSUBAKI", parts={"size": no})
        yield Item(f"connecting link for {st}roller chain size {no}", "chain", (f"CONN LINK #{no}", f"LINK, CONNECTING, {no}", f"Connecting Link #{no}"), round(p * .03 + .6, 2), 1, "TSUBAKI", box=5, parts={"size": no})
        if not st:
            yield Item(f"offset link for roller chain size {no}", "chain", (f"OFFSET LINK #{no}", f"LINK, OFFSET, {no}", f"Offset Link #{no}"), round(p * .05 + .9, 2), 1, "TSUBAKI", box=5, parts={"size": no})
    for no in ("40", "50", "60"):
        yield Item(f"roller chain, size {no}, 10 feet, 304 stainless steel", "chain", (f"ROLLER CHAIN #{no} 10FT 304SS", f"CHAIN, ROLLER, {no}, 10 FT, STAINLESS 304", f"Roller Chain #{no} 10' 304 Stainless"), {"40": 190, "50": 260, "60": 340}[no], 1, "TSUBAKI", parts={"size": no, "material": "stainless"})
        for t in (12, 15, 18, 20, 24, 30):
            for bore in ("5/8", "3/4", "1"):
                yield Item(f"steel sprocket for size {no} chain, {t} teeth, type B hub, finished bore {bore} inch with keyway", "chain", (f"SPROCKET {no}B{t} {bore} FB", f"SPROCKET, {no}B{t}, {bore} BORE, FINISHED", f"Sprocket {no}B{t} x {bore} Finished Bore"), round(9 + t * .9 + int(no) * .1, 2), 1, "MARTIN", f"{no}B{t}FBX{bore}".replace("/", "-"), parts={"size": no, "teeth": str(t), "bore": bore})


DASH = [*range(10, 29), *range(110, 133), *range(210, 235), *range(325, 341)]


def seals() -> Iterator[Item]:
    for mat, m, x in (("nitrile (Buna-N), 70 durometer", ("NBR 70", "BUNA-N 70", "Nitrile 70A"), 1.0), ("Viton (FKM), 75 durometer", ("VITON 75", "FKM 75", "Viton 75A"), 5.0), ("EPDM, 70 durometer", ("EPDM 70", "EPDM 70", "EPDM 70A"), 1.6)):
        for n in DASH:
            if "EPDM" in mat and n % 2:
                continue
            yield Item(f"O-ring, dash size {n:03d}, {mat}", "seal", (f"O-RING -{n:03d} {m[0]}", f"O-RING, AS568-{n:03d}, {m[1]}", f"O-Ring {n:03d} {m[2]}"), round((3 + n * .05) * x, 2), 100, box=100, parts={"dash size": f"{n:03d}", "material": mat})
    for d in ("20x35x7", "25x40x7", "25x47x7", "30x47x7", "30x52x10", "35x52x7", "35x62x10", "40x62x10", "45x62x8", "50x72x8", "50x80x10", "60x80x8"):
        for mat, m in (("nitrile", ("NBR", "NBR", "Nitrile")), ("Viton", ("VITON", "FKM", "Viton"))):
            yield Item(f"metric oil seal (rotary shaft seal), {d.replace('x', ' x ')} mm, double lip, {mat}", "seal", (f"OIL SEAL {d.upper()} TC {m[0]}", f"SEAL, OIL, {d.upper()}, DOUBLE LIP, {m[1]}", f"Oil Seal {d} TC {m[2]}"), round((3 + int(d[:2]) * .08) * (3.5 if mat == "Viton" else 1), 2), 1, parts={"dimensions": d, "material": mat})


def pipe() -> Iterator[Item]:
    sizes = {"1/8": .7, "1/4": .8, "3/8": .9, "1/2": 1.0, "3/4": 1.3, "1": 1.9, "1-1/4": 2.7, "1-1/2": 3.2, "2": 4.5}
    kinds = {"90 degree elbow": ("ELBOW 90", "ELBOW, 90 DEG", "90 Elbow"), "45 degree elbow": ("ELBOW 45", "ELBOW, 45 DEG", "45 Elbow"), "tee": ("TEE", "TEE", "Tee"), "coupling": ("CPLG", "COUPLING", "Coupling"), "union": ("UNION", "UNION", "Union"), "cap": ("CAP", "CAP", "Cap"),
             "street elbow, 90 degree": ("STREET ELL 90", "ELBOW, STREET, 90 DEG", "90 Street Elbow")}
    mats = {"class 150 malleable iron, black": (("150# BLK MI THRD", "150#, BLACK MALLEABLE, THREADED", "150# Black Malleable Threaded"), 1.0), "class 150 malleable iron, galvanized": (("150# GALV MI THRD", "150#, GALV MALLEABLE, THREADED", "150# Galvanized Malleable Threaded"), 1.35),
            "class 3000 forged steel": (("3000# FS THRD", "3000#, FORGED STEEL, THREADED", "3000# Forged Steel Threaded"), 3.4), "class 150 304 stainless steel": (("150# 304SS THRD", "150#, STAINLESS 304, THREADED", "150# 304 Stainless Threaded"), 4.5),
            "class 150 316 stainless steel": (("150# 316SS THRD", "150#, STAINLESS 316, THREADED", "150# 316 Stainless Threaded"), 5.8)}
    for mat, (m, mf) in mats.items():
        for kind, k in kinds.items():
            if "3000" in mat and "street" in kind:
                continue
            for s, x in sizes.items():
                yield Item(f"pipe fitting, {kind}, {s} inch, threaded, {mat}", "pipe fitting", (f"{k[0]} {s} {m[0]}", f"{k[1]}, {s}, {m[1]}", f"{k[2]} {s} {m[2]}"), round(2.1 * x * mf * (1.8 if kind == "union" else 1), 2), 1, parts={"size": s, "grade or material": mat, "kind": kind})
    for mat, m, x in (("steel, schedule 40, black", ("SCH 40 BLK STL", "SCH 40, BLACK STEEL", "Sch 40 Black Steel"), 1.0), ("steel, schedule 40, galvanized", ("SCH 40 GALV STL", "SCH 40, GALV STEEL", "Sch 40 Galvanized Steel"), 1.3), ("316 stainless steel, schedule 40", ("SCH 40 316SS", "SCH 40, STAINLESS 316", "Sch 40 316 Stainless"), 5.0)):
        for s in ("1/4", "3/8", "1/2", "3/4", "1", "1-1/2", "2"):
            for ln in ("close", "2", "3", "4", "6", "12"):
                if s in ("1-1/2", "2") and ln == "2":
                    continue
                t = ln.upper() if ln == "close" else ln
                yield Item(f"pipe nipple, {s} inch, {'close (shortest, all thread)' if ln == 'close' else ln + ' inches long'}, {mat}", "pipe fitting", (f"NIPPLE {s}X{t} {m[0]}", f"NIPPLE, PIPE, {s} X {t}, {m[1]}", f"Pipe Nipple {s} x {ln.title()} {m[2]}"),
                           round((.7 + sizes[s] * .5 * (1 if ln == "close" else 1 + int(ln) * .2)) * x, 2), 1, box=25, parts={"size": s, "length": ln, "grade or material": mat})
    for mat, m, x in (("brass", ("BRS", "BRASS", "Brass"), 1.0), ("316 stainless steel", ("316SS", "STAINLESS 316", "316 Stainless"), 2.4)):
        for s, f in list(sizes.items())[1:]:
            pr = ("600 WOG", "600 WOG", "600 WOG") if mat == "brass" else ("1000 WOG",) * 3
            yield Item(f"ball valve, {s} inch, threaded, {pr[0]}, full port, {mat}, two-piece body", "valve", (f"BALL VLV {s} {m[0]} {pr[0]} FP THRD 2PC", f"VALVE, BALL, {s}, {m[1]}, {pr[0]}, FULL PORT, THREADED, 2 PC", f"Ball Valve {s} {m[2]} {pr[0]} Full Port Threaded 2-Piece"), round(9 * f * x, 2), 1, "APOLLO", lead=12, parts={"size": s, "grade or material": mat})
            if mat == "brass":
                for kind, k in (("gate valve", ("GATE VLV", "VALVE, GATE", "Gate Valve")), ("swing check valve", ("SWING CHK VLV", "VALVE, CHECK, SWING", "Swing Check Valve"))):
                    yield Item(f"{kind}, {s} inch, threaded, class 125, bronze", "valve", (f"{k[0]} {s} BRZ 125# THRD", f"{k[1]}, {s}, BRONZE, 125#, THREADED", f"{k[2]} {s} Bronze 125# Threaded"), round(14 * f, 2), 1, "NIBCO", lead=12, parts={"size": s, "kind": kind})


OTHER = [("GLOVE, NITRILE, DISPOSABLE, {}, 100/BX", ["S", "M", "L", "XL"], 12.5, "disposable nitrile gloves, size {}, box of 100"), ("GLOVE, LEATHER DRIVER, {}", ["M", "L", "XL"], 9.8, "leather driver work gloves, size {}"), ("SAFETY GLASSES CLEAR LENS {}", ["ANTI-FOG", "UNCOATED"], 3.2, "safety glasses, clear lens, {}"),
         ("CUT-OFF WHEEL 4-1/2 X {} X 7/8 A60T", [".045", "1/16"], 2.4, "cut-off wheel 4-1/2 inch, {} thick, 7/8 arbor"), ("FLAP DISC 4-1/2 X 7/8 {} GRIT ZIRC", ["40", "60", "80", "120"], 6.9, "zirconia flap disc 4-1/2 inch, {} grit"), ("DRILL BIT JOBBER HSS {}", ["1/8", "3/16", "1/4", "5/16", "3/8", "1/2"], 3.1, "HSS jobber drill bit {} inch"),
         ("GREASE EP2 LITHIUM {} CARTRIDGE", ["14 OZ"], 6.4, "lithium EP2 grease, {} cartridge"), ("THREADLOCKER BLUE 242 {}", ["10 ML", "50 ML"], 14.0, "blue threadlocker 242, {} bottle"), ("CABLE TIE {} BLK UV 100/PK", ["8 IN", "11 IN", "14 IN"], 7.7, "black UV cable ties {} long, pack of 100"), ("HEX KEY SET {}", ["SAE 13 PC", "METRIC 9 PC"], 18.0, "hex key set {}"),
         ("TAPE PTFE THREAD SEAL {} X 520", ["1/2", "3/4"], 1.1, "PTFE thread seal tape {} inch x 520 inch"), ("HOSE CLAMP WORM GEAR SS #{}", ["8", "12", "20", "28", "40"], 1.2, "stainless worm gear hose clamp size {}")]


def others() -> Iterator[Item]:
    for text, variants, p, plain in OTHER:
        for k, v in enumerate(variants):
            t = text.format(v)
            yield Item(plain.format(v), "other", (t, t, t), round(p * (1 + k * .15), 2), 1, parts={"variant": v})


@dataclass
class Company:
    items: list[Item]
    tables: dict[str, list[dict[str, Any]]]
    twins: dict[str, str]  # an item entered twice: second number -> first number


def build(seed: int = SEED) -> Company:
    rnd = random.Random(seed)
    items: list[Item] = [i for f in (bolts, socket, other_screws, nuts, washers, rods, bearings, belts, chain, seals, pipe, others) for i in f()]
    n = 100100
    for it in items:
        n += rnd.choice((1, 1, 2, 3))
        it.number = str(n)
        it.description = it.styles[rnd.choices((0, 1, 2), (6, 3, 1))[0]]
    twins: dict[str, str] = {}
    second = []
    for it in rnd.sample([i for i in items if i.group in ("bolt", "nut", "washer", "pipe fitting")], 30):  # typed in again by somebody who did not find it
        n += 1
        other = next(s for s in it.styles if s != it.description)
        second.append(Item(**{**it.__dict__, "number": str(n), "description": other}))
        twins[str(n)] = it.number
    items += second
    warehouses = [{"warehouse": "CHI", "name": "Chicago"}, {"warehouse": "DAL", "name": "Dallas"}, {"warehouse": "ATL", "name": "Atlanta"}]
    rows, stock = [], []
    gone = {i.number for i in rnd.sample([i for i in items if i.group == "bearing" and i.brand == "NTN"], 6)}
    lookup = {(i.parts.get("number"), i.parts.get("seal"), i.parts.get("clearance"), i.brand): i.number for i in items if i.group == "bearing"}
    for it in items:
        replaced = lookup.get((it.parts.get("number"), it.parts.get("seal"), it.parts.get("clearance"), "SKF"), "") if it.number in gone else ""
        rows.append({"item_number": it.number, "description": it.description, "brand": it.brand, "manufacturer_part_number": it.maker_number, "former_number": f"X{int(it.number) - 90000}" if rnd.random() < .04 else "", "uom": it.uom, "box_quantity": it.box or "", "case_quantity": it.box * 12 if it.box else "",
                     "sell_multiple": "", "list_price": f"{it.price:.2f}", "price_per": it.per, "cost": f"{it.price * rnd.uniform(.52, .68):.2f}", "lead_time_days": it.lead, "status": "DISCONTINUED" if it.number in gone else "ACTIVE", "replaced_by": replaced})
        for w in warehouses:
            if rnd.random() < .62:
                qty = int(rnd.lognormvariate(6.2 if it.per > 1 else 3.0, 1.0))
                stock.append({"item_number": it.number, "warehouse": w["warehouse"], "bin": f"{rnd.choice('ABCDEFGH')}-{rnd.randint(1, 40):02d}-{rnd.randint(1, 6)}", "on_hand": qty, "reserved": int(qty * rnd.choice((0, 0, 0, .1, .3)))})
    customers = [("C1001", "Prairie Grain Systems", "prairiegrain.example", "CHI", 8), ("C1002", "Hollis Machine & Fabrication", "hollismachine.example", "CHI", 5), ("C1003", "Gulf Bend Water Authority", "gulfbendwater.example", "DAL", 0), ("C1004", "Redstone Conveyor Co", "redstoneconveyor.example", "ATL", 12),
                 ("C1005", "Lakeshore Foods Inc", "lakeshorefoods.example", "CHI", 6), ("C1006", "Tri-County Paper", "tricountypaper.example", "ATL", 10), ("C1007", "Mesa Verde Mining Supply", "mesaverdemining.example", "DAL", 15), ("C1008", "Atkins Marine Repair", "atkinsmarine.example", "DAL", 0)]
    suppliers = [("S201", "Midland Fastener Import", "midlandfastener.example"), ("S202", "Continental Bearing Wholesale", "continentalbearing.example"), ("S203", "Great Lakes Pipe & Valve", "greatlakespv.example")]
    live = [i for i in items if i.number not in gone and i.number not in twins and i.number not in twins.values()]
    cust_items, history, prices = [], [], []
    for cid, _, _, _, _ in customers:
        bought = rnd.sample(live, 90)
        for k, it in enumerate(bought):
            history.append({"customer_id": cid, "item_number": it.number, "date": f"2026-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}", "quantity": rnd.choice((10, 25, 50, 100, 200)) if it.per > 1 else rnd.choice((1, 2, 4, 6, 10))})
            if k < 25:
                cust_items.append({"customer_id": cid, "customer_part_number": f"{cid[-1]}{rnd.randint(10, 99)}-{rnd.randint(1000, 9999)}", "item_number": it.number})
            if k % 3 == 0:
                prices.append({"customer_id": cid, "item_number": it.number, "price": f"{it.price * rnd.uniform(.78, .9):.2f}", "price_per": it.per, "valid_to": rnd.choice(("2027-06-30", "2027-12-31", "", "2026-06-30"))})
    supplies = {"S201": ("bolt", "nut", "washer", "socket screw"), "S202": ("bearing", "belt", "chain"), "S203": ("pipe fitting", "valve")}
    sup_items = []
    cost = {r["item_number"]: r["cost"] for r in rows}
    for sid, groups in supplies.items():
        for k, it in enumerate(rnd.sample([i for i in live if i.group in groups], 160)):
            sup_items.append({"supplier_id": sid, "supplier_part_number": it.maker_number or f"{sid[1:]}-{k + 5000}", "item_number": it.number, "cost": cost[it.number], "cost_per": it.per})
    cross = [{"their_number": f"9{rnd.randint(1000, 9999)}A{rnd.randint(100, 999)}", "seller": "another distributor", "item_number": it.number} for it in rnd.sample([i for i in live if i.group in ("bolt", "nut", "washer", "socket screw")], 150)]
    tables = {"items": rows, "stock": stock, "warehouses": warehouses, "customers": [dict(zip(("customer_id", "name", "email_domain", "warehouse", "discount_pct"), c)) for c in customers],
              "suppliers": [dict(zip(("supplier_id", "name", "email_domain"), s)) for s in suppliers], "customer_items": cust_items, "customer_prices": prices, "history": history, "supplier_items": sup_items, "cross_references": cross}
    return Company(items, tables, twins)


def write(folder: Path, company: Company | None = None, headings_only: bool = False) -> Company:
    company = company or build()
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in company.tables.items():
        with open(folder / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rows[0]))
            w.writeheader()
            w.writerows([] if headings_only else rows)
    return company
