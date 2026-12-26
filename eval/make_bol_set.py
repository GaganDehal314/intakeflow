"""Build the labeled bill of lading set (eval/packs/bill_of_lading): documents and cases.yaml.

    python eval/make_bol_set.py

All companies, people, item numbers and streets are invented. The set looks like one day at a freight
terminal: seven shippers that each use one layout again and again (six documents each, three with a text
layer and two that only ever arrive as scans), and the odd ones: a handwritten form, a phone photo, a stack
of papers scanned in one go, a second scan of a bill already entered, a delivery receipt. WEEK adds the days before,
in worse shape: carbon copies, more handwriting, more phone pictures, stamps and folds (wear.py).

Every value is written once, in SHIPMENTS. The page and its label are both made from it, so they cannot
disagree. `off` lists what was planted wrong on purpose, and `flags` what the checks have to say about it.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import reportlab.rl_config
import yaml
from make_packs import join
from make_po_set import _images_to_pdf, _scan
from PIL import Image, ImageChops, ImageFilter
from reportlab.graphics.barcode import code128
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from wear import fax, paper, pen, phone, ring, stamp

reportlab.rl_config.invariant = 1

HERE = Path(__file__).parent
ROOT = HERE / "packs" / "bill_of_lading"
pdfmetrics.registerFont(TTFont("Hand", str(HERE / "fonts" / "Caveat-Bold.ttf")))
pdfmetrics.registerFont(TTFont("Kalam", str(HERE / "fonts" / "Kalam-Regular.ttf")))
pdfmetrics.registerFont(TTFont("Reenie", str(HERE / "fonts" / "ReenieBeanie.ttf")))

SHIPPERS = {
    "harlan": ("Harlan Tool & Fastener Co", "2200 Industrial Dr", "Rockford", "IL", "61109"),
    "prairie": ("Prairie Coatings Inc", "415 Solvent Way", "Des Moines", "IA", "50313"),
    "lakeshore": ("Lakeshore Store Fixtures LLC", "900 Harbor Rd", "Milwaukee", "WI", "53207"),
    "corvid": ("Corvid Home Supply", "7100 Distribution Pkwy", "Indianapolis", "IN", "46241"),
    "midvale": ("Midvale Machine Works", "77 Foundry St", "Peoria", "IL", "61604"),
    "ferris": ("Ferris & Daughter Pump Repair", "RR 2 Box 118", "Dubuque", "IA", "52001"),
}
NORTHLANE = ("Northlane Logistics LLC", "350 Exchange St Ste 1200", "Chicago", "IL", "60604")
TAMARACK = ("Tamarack Freight Audit & Pay", "PO Box 7710", "Minneapolis", "MN", "55440")
GLF = ("Great Lakes Fabrication LLC", "1550 Commerce Pkwy", "Toledo", "OH", "43612")
SUMMIT = ("Summit Building Products", "480 Quarry Rd", "Cedar Rapids", "IA", "52404")
HEART = ("Heartland Farm & Ranch Supply", "6200 Grain Belt Hwy", "Omaha", "NE", "68117")
BLUE = ("Bluestem Retail Group", "1010 Market Ave", "Kansas City", "MO", "64106")

# Where the carrier delivers. Every consignee is here except the one planted as not served.
SERVED = {
    "43612": "TOL", "52404": "CID", "68117": "OMA", "64106": "MKC", "55408": "MSP", "63118": "STL", "46804": "FWA",
    "49503": "GRR", "61604": "PIA", "53713": "MSN", "40209": "SDF", "45215": "CVG", "43207": "CMH", "48150": "DTW",
    "57104": "FSD", "66614": "TOP", "62703": "SPI", "54304": "GRB", "47715": "EVV", "65807": "SGF", "50313": "DSM",
    "61109": "RFD", "46241": "IND", "53207": "MKE", "55811": "DLH", "52001": "DBQ",
}

SCALE = [(50, 50), (35, 55), (30, 60), (22.5, 65), (15, 70), (12, 85), (10, 92.5), (8, 100), (6, 125), (4, 175), (2, 250), (1, 300), (0, 400)]
# item, sub, fixed class (None: by density)
BOLTS, TOOLS, PAINT, SOLVENT = ("901120", "00", 50), ("901340", "01", 70), ("902210", "00", 55), ("902260", "00", 65)
DISPLAY, SHELVING, HOUSE, LAMPS = ("903510", "02", None), ("903540", "00", None), ("904410", "00", None), ("904475", "03", None)
PARTS, PIPE, FEED, PUMPS = ("905120", "00", 65), ("905300", "01", None), ("906015", "00", 60), ("906230", "00", 85)


def row(units: int, kind: str, pieces: int, what: str, weight: int, item: tuple, dims: tuple | None = None, cls: float | None = None,
        hm: tuple | None = None) -> dict[str, Any]:
    """One commodity row. `cls` prints another class than the right one; hm = (UN number, hazard class, packing group)."""
    right = item[2]
    if right is None:
        assert dims, what
        density = weight / (dims[0] * dims[1] * dims[2] * units / 1728)
        right = next(c for low, c in SCALE if density >= low)
        # Stay clear of a step, so that rounding never decides the class.
        assert all(abs(density - low) > 0.1 for low, _ in SCALE[:-1]), (what, density)
    return {"units": units, "kind": kind, "pieces": pieces, "what": what, "weight": weight, "item": item[0], "sub": item[1],
            "class": cls or right, "dims": dims, "hm": hm}


def bol(shipper: str, no: str, pro: str, date: str, to: tuple, terms: str, po: str, rows: list[dict], *, bill: tuple | None = None,
        services: tuple = (), cod: float | None = None, phone: str | None = None, note: str = "", signed: int | None = None,
        driver: str = "R. Ortiz", total_weight: int | None = None, status: str = "exported", flags: tuple = (), ship_from: tuple | None = None, font: str = "Hand", wear: Any = None) -> dict[str, Any]:
    units = sum(r["units"] for r in rows)
    return {"layout": shipper, "from": ship_from or SHIPPERS.get(shipper), "no": no, "pro": pro, "date": date, "to": to, "terms": terms, "po": po,
            "rows": rows, "bill": bill, "services": services, "cod": cod, "phone": phone, "note": note, "driver": driver,
            "signed": units if signed is None else signed, "units": units,
            "weight": total_weight or sum(r["weight"] for r in rows), "status": status, "flags": flags, "font": font, "wear": wear}


HOLD = "needs_review"
CHEM = "1-800-555-0119"

SHIPMENTS: dict[str, dict[str, Any]] = {
    # ---- Harlan: the standard form most US shippers use, printed by their ERP
    "harlan_1": bol("harlan", "HTF-0088213", "604-118820", "2026-12-14", GLF, "prepaid", "GL-21207", [
        row(3, "PLT", 144, "Hex bolts, steel, zinc plated, in boxes", 5480, BOLTS), row(1, "PLT", 36, "Hand tools, wrenches and sockets", 612, TOOLS)]),
    "harlan_2": bol("harlan", "HTF-0088219", "604-118831", "2026-12-14", SUMMIT, "collect", "SBP-7741, SBP-7746", [
        row(2, "PLT", 96, "Lag screws, steel, in boxes", 3310, BOLTS)], driver="R. Ortiz"),
    "harlan_3": bol("harlan", "HTF-0088226", "604-118846", "2026-12-15", ("Mill City Hardware", "2935 Garfield Ave", "Minneapolis", "MN", "55408"), "prepaid", "MCH-3390", [
        row(2, "PLT", 80, "Machine screws and nuts, steel", 2890, BOLTS), row(1, "SKD", 24, "Hand tools, pry bars", 745, TOOLS), row(1, "CTN", 1, "Hand tools, torque wrenches", 38, TOOLS)],
        services=("liftgate",), note="No dock at consignee. Liftgate required.", total_weight=3763, status=HOLD, flags=("weight_total",)),
    "harlan_4": bol("harlan", "HTF-0088230", "604-118853", "2026-12-15", ("Gateway Fastener Supply", "3401 Cherokee St", "St. Louis", "MO", "63118"), "prepaid", "GFS-10082", [
        row(4, "PLT", 192, "Structural bolts, steel, in kegs and boxes", 7720, BOLTS)], driver="T. Banks"),
    "harlan_5": bol("harlan", "HTF-0088241", "604-118867", "2026-12-16", ("Three Rivers Industrial", "5120 Illinois Rd", "Fort Wayne", "IN", "46804"), "prepaid", "TRI-5518", [
        row(1, "PLT", 40, "Hand tools, hammers and chisels", 980, TOOLS, cls=50), row(2, "PLT", 100, "Washers, steel, in boxes", 3620, BOLTS)],
        status=HOLD, flags=("class_differs",)),
    "harlan_6": bol("harlan", "HTF-0088244", "604-118870", "2026-12-16", ("Furniture City Millwork", "815 Monroe Ave NW", "Grand Rapids", "MI", "49503"), "collect", "FCM-2207", [
        row(1, "PLT", 48, "Wood screws, steel, in boxes", 1450, BOLTS)], services=("appointment",), note="Call 616-555-0133 for delivery appointment.",
        driver="T. Banks", status=HOLD, flags=("payer_not_found",)),
    # ---- Prairie: paint and solvent, so hazardous materials
    "prairie_1": bol("prairie", "PC55120", "604-119002", "2026-12-14", HEART, "prepaid", "HFR 88120", [
        row(2, "PLT", 72, "PAINT", 3140, PAINT, hm=("UN1263", "3", "II")), row(1, "PLT", 48, "Paint, latex, not regulated", 2210, PAINT)], phone=CHEM),
    "prairie_2": bol("prairie", "PC55127", "604-119015", "2026-12-14", ("River Bluff Decorating", "2400 SW Adams St", "Peoria", "IL", "61604"), "prepaid", "RB-614", [
        row(1, "PLT", 36, "PAINT", 1565, PAINT, hm=("UN1263", "3", "II"))], status=HOLD, flags=("hazmat_phone",)),
    "prairie_3": bol("prairie", "PC55131", "604-119021", "2026-12-15", BLUE, "collect", "BRG-400177", [
        row(6, "PLT", 288, "Paint, latex, not regulated", 12960, PAINT)], driver="K. Lindqvist"),
    "prairie_4": bol("prairie", "PC55138", "604-119034", "2026-12-16", ("Capitol Coatings Supply", "1702 S Park St", "Madison", "WI", "53713"), "prepaid", "CCS-9914", [
        row(4, "DRM", 4, "Industrial thinner", 1720, SOLVENT, hm=("", "", "")), row(1, "PLT", 40, "Paint, latex, not regulated", 1835, PAINT)],
        phone=CHEM, status=HOLD, flags=("hazmat_details",)),
    "prairie_5": bol("prairie", "PC55142", "604-119040", "2026-12-16", ("Falls City Paint Center", "4600 Crittenden Dr", "Louisville", "KY", "40209"), "prepaid", "FCP-2026-118", [
        row(2, "PLT", 64, "PAINT", 2875, PAINT, hm=("UN1263", "3", "III")), row(3, "DRM", 3, "PAINT RELATED MATERIAL", 1290, SOLVENT, hm=("UN1263", "3", "II")),
        row(1, "PLT", 30, "Paint, latex, not regulated", 1380, PAINT)], phone=CHEM, services=("liftgate",), note="Deliver with liftgate.", driver="K. Lindqvist"),
    "prairie_6": bol("prairie", "PC55149", "604-119058", "2026-12-17", ("Queen City Finishes", "10200 Wayne Ave", "Cincinnati", "OH", "45215"), "prepaid", "QCF-3021", [
        row(3, "PLT", 108, "PAINT", 4710, PAINT, hm=("UN1263", "3", "II"))], phone=CHEM, signed=2, status=HOLD, flags=("driver_count",)),
    # ---- Lakeshore: classed by density, only ever scanned
    "lakeshore_1": bol("lakeshore", "LS-26-4471", "604-119210", "2026-12-14", BLUE, "prepaid", "BRG-400121", [
        row(2, "CRATE", 2, "Display counters, set up", 640, DISPLAY, (72, 40, 50)), row(3, "PLT", 45, "Metal shelving, knocked down flat", 3150, SHELVING, (48, 40, 30))]),
    "lakeshore_2": bol("lakeshore", "LS-26-4478", "604-119224", "2026-12-15", ("Buckeye Outfitters #14", "1880 S High St", "Columbus", "OH", "43207"), "prepaid", "BO14-0092", [
        row(4, "CRATE", 4, "Display fixtures, set up", 720, DISPLAY, (60, 48, 60), cls=125)], status=HOLD, flags=("density_class",)),
    "lakeshore_3": bol("lakeshore", "LS-26-4483", "604-119237", "2026-12-15", ("Motor City Sporting", "31555 Plymouth Rd", "Livonia", "MI", "48150"), "prepaid", "MCS-7702", [
        row(1, "PLT", 20, "Metal shelving, knocked down flat", 1180, SHELVING, (48, 40, 36)), row(1, "PLT", 12, "Peg hooks and brackets, display", 410, DISPLAY, (48, 40, 40)),
        row(1, "CRATE", 1, "Checkout counter, set up", 385, DISPLAY, (84, 36, 44)), row(1, "PLT", 8, "Sign holders, display", 210, DISPLAY, (48, 40, 38))], services=("inside",),
        note="INSIDE DELIVERY TO STOCK ROOM"),
    "lakeshore_4": bol("lakeshore", "LS-26-4490", "604-119249", "2026-12-16", ("High Plains Mercantile", "220 N Main St", "Rapid City", "SD", "57701"), "prepaid", "HPM-311", [
        row(2, "PLT", 24, "Metal shelving, knocked down flat", 2060, SHELVING, (48, 40, 32))], status=HOLD, flags=("delivery_terminal_not_found",)),
    "lakeshore_5": bol("lakeshore", "LS-26-4497", "604-119255", "2026-12-16", ("Sioux Empire Outdoors", "3700 N Cliff Ave", "Sioux Falls", "SD", "57104"), "prepaid", "SEO-1550", [
        row(2, "BDL", 30, "Gondola uprights, display, steel", 900, DISPLAY, (120, 24, 20)), row(2, "PLT", 28, "Metal shelving, knocked down flat", 2400, SHELVING, (48, 40, 34))],
        flags=("extreme_length",)),
    "lakeshore_6": bol("lakeshore", "LS-26-4502", "604-119268", "2026-12-17", ("Capital Bikes & Ski", "2900 SW Topeka Blvd", "Topeka", "KS", "66614"), "prepaid", "CBS-204", [
        row(1, "CRATE", 1, "Display case with glass, set up", 290, DISPLAY, (60, 30, 48))], services=("liftgate", "appointment"),
        note="LIFTGATE NEEDED. CALL 785-555-0160 BEFORE DELIVERY"),
    # ---- Corvid: household goods, landscape, long lists, only ever scanned
    "corvid_1": bol("corvid", "80044120", "604-119402", "2026-12-14", ("Lincoln Home Center", "3020 Wabash Ave", "Springfield", "IL", "62703"), "prepaid", "4500881", [
        row(1, "PLT", 24, "Table lamps", 260, LAMPS, (48, 40, 62)), row(2, "PLT", 60, "Storage baskets, household", 540, HOUSE, (48, 40, 70)),
        row(1, "PLT", 40, "Picture frames, household", 505, HOUSE, (48, 40, 44))]),
    "corvid_2": bol("corvid", "80044133", "604-119415", "2026-12-15", ("Packerland Living", "1555 Mike McCarthy Way", "Green Bay", "WI", "54304"), "prepaid", "PL-60021", [
        row(2, "PLT", 36, "Floor lamps", 410, LAMPS, (48, 40, 72)), row(1, "PLT", 32, "Kitchen canisters, household", 620, HOUSE, (48, 40, 50)),
        row(1, "PLT", 18, "Mirrors, household", 470, HOUSE, (48, 40, 56)), row(1, "PLT", 50, "Bath accessories, household", 380, HOUSE, (48, 40, 60)),
        row(1, "PLT", 20, "Rugs, household", 890, HOUSE, (60, 48, 40)), row(1, "PLT", 28, "Desk lamps", 240, LAMPS, (48, 40, 58))]),
    "corvid_3": bol("corvid", "80044140", "604-119421", "2026-12-15", ("Pocket City Interiors", "801 S Green River Rd", "Evansville", "IN", "47715"), "prepaid", "PCI-771", [
        row(5, "PLT", 150, "Storage baskets, household", 1350, HOUSE, (48, 40, 70))], signed=4, status=HOLD, flags=("driver_count",)),
    "corvid_4": bol("corvid", "80044158", "604-119438", "2026-12-16", ("Dana Whitfield", "1417 E Portland St", "Springfield", "MO", "65807"), "prepaid", "WEB-119284", [
        row(1, "CTN", 1, "Floor lamp", 28, LAMPS, (62, 16, 16))], services=("residential", "liftgate", "appointment"),
        note="HOME DELIVERY - LIFTGATE - CALL 417-555-0188 TO SCHEDULE"),
    "corvid_5": bol("corvid", "80044166", "604-119444", "2026-12-16", HEART, "collect", "HFR 88144", [
        row(2, "PLT", 48, "Mailboxes and planters, household", 760, HOUSE, (48, 40, 56)), row(1, "PLT", 36, "Lanterns", 310, LAMPS, (48, 40, 52))]),
    "corvid_6": bol("corvid", "80044171", "604-119450", "2026-12-17", ("Twin Ports Home", "4120 Haines Rd", "Duluth", "MN", "55811"), "prepaid", "TPH-0915", [
        row(1, "PLT", 24, "Table lamps", 260, LAMPS, (48, 40, 62), cls=125), row(1, "PLT", 30, "Storage baskets, household", 270, HOUSE, (48, 40, 70)),
        row(1, "PLT", 22, "Wall clocks, household", 340, HOUSE, (48, 40, 48))], status=HOLD, flags=("density_class",)),
    # ---- Northlane: a broker's form. The shipper changes, the broker pays
    "northlane_1": bol("northlane", "NL-7702218", "604-119601", "2026-12-14", GLF, "third_party", "GL-21199", [
        row(2, "SKD", 2, "Machinery parts, cast iron", 3890, PARTS)], bill=NORTHLANE, ship_from=("Dubuque Pattern Works", "505 Cedar Cross Rd", "Dubuque", "IA", "52003")),
    "northlane_2": bol("northlane", "NL-7702231", "604-119618", "2026-12-15", ("Capitol Pump & Well", "2211 Seminole Hwy", "Madison", "WI", "53713"), "third_party", "CPW-118", [
        row(1, "CRATE", 1, "Pump, centrifugal, power", 860, PUMPS), row(4, "BDL", 80, "Plastic pipe, rigid, 2 in", 1440, PIPE, (120, 24, 24)), row(1, "PLT", 16, "Machinery parts, impellers", 730, PARTS)],
        bill=NORTHLANE, ship_from=("Hoosier Flow Products", "6400 W Minnesota St", "Indianapolis", "IN", "46241"), flags=("extreme_length",)),
    "northlane_3": bol("northlane", "NL-7702240", "604-119625", "2026-12-15", HEART, "third_party", "HFR 88131", [
        row(10, "PLT", 400, "Feed supplements in 50 lb bags", 20500, FEED)], bill=NORTHLANE, ship_from=("Cedar Valley Nutrition", "1200 Miller Ave SW", "Cedar Rapids", "IA", "52404")),
    "northlane_4": bol("northlane", "NL-7702252", "604-119639", "2026-12-16", ("Key City Machine", "3155 Dodge St", "Dubuque", "IA", "52001"), "third_party", "KCM-8841", [
        row(1, "SKD", 1, "Machinery parts, gearbox housing", 1240, PARTS)], bill=TAMARACK, ship_from=("Rock River Castings", "1901 Kishwaukee St", "Rockford", "IL", "61109"),
        status=HOLD, flags=("customer_on_hold",)),
    "northlane_5": bol("northlane", "NL-7702259", "604-119644", "2026-12-16", SUMMIT, "third_party", "SBP-7760", [
        row(3, "BDL", 60, "Plastic conduit, rigid, 1 in", 990, PIPE, (120, 20, 20)), row(2, "PLT", 40, "Machinery parts, couplings", 2150, PARTS)],
        bill=NORTHLANE, ship_from=("Hoosier Flow Products", "6400 W Minnesota St", "Indianapolis", "IN", "46241"), total_weight=3410, status=HOLD, flags=("weight_total", "extreme_length")),
    "northlane_6": bol("northlane", "NL-7702266", "604-119652", "2026-12-17", ("Ozark Water Systems", "2750 W Division St", "Springfield", "MO", "65807"), "third_party", "OWS-5512", [
        row(2, "CRATE", 2, "Pumps, power, submersible", 1310, PUMPS)], bill=NORTHLANE, cod=2480.00, services=("liftgate",), note="Liftgate at delivery. Collect COD check before release.",
        ship_from=("Hoosier Flow Products", "6400 W Minnesota St", "Indianapolis", "IN", "46241")),
    # ---- the odd ones
    "handwritten": bol("hand", "1147", "604-119803", "2026-12-17", GLF, "collect", "GL-21222", [
        row(1, "PLT", 6, "Machinery parts", 910, PARTS), row(2, "SKD", 2, "Pumps", 640, PUMPS)], ship_from=("Rock River Castings", "1901 Kishwaukee St", "Rockford", "IL", "61109"), driver="T. Banks"),
    "photo": bol("harlan", "HTF-0088259", "604-118892", "2026-12-17", BLUE, "prepaid", "BRG-400190", [
        row(2, "PLT", 72, "Hex nuts, steel, in boxes", 2760, BOLTS), row(1, "PLT", 30, "Hand tools, clamps", 690, TOOLS)], driver="T. Banks"),
    "stack_1": bol("prairie", "PC55156", "604-119066", "2026-12-17", HEART, "prepaid", "HFR 88150", [
        row(1, "PLT", 36, "PAINT", 1590, PAINT, hm=("UN1263", "3", "II"))], phone=CHEM, driver="K. Lindqvist"),
    "stack_2": bol("lakeshore", "LS-26-4511", "604-119275", "2026-12-17", ("Buckeye Outfitters #14", "1880 S High St", "Columbus", "OH", "43207"), "prepaid", "BO14-0097", [
        row(2, "PLT", 26, "Metal shelving, knocked down flat", 2230, SHELVING, (48, 40, 32))], driver="K. Lindqvist"),
    "stack_3": bol("northlane", "NL-7702271", "604-119660", "2026-12-17", SUMMIT, "third_party", "SBP-7771", [
        row(1, "SKD", 1, "Machinery parts, conveyor frame", 1475, PARTS)], bill=NORTHLANE, ship_from=("Dubuque Pattern Works", "505 Cedar Cross Rd", "Dubuque", "IA", "52003"), driver="K. Lindqvist"),
}

PEORIA_PAINT, TRI_COUNTY = ("Prairie Paint & Glass", "508 Main St", "Peoria", "IL", "61604"), ("Tri-County Implement", "4400 S Limit Ave", "Springfield", "MO", "65807")
BAYSIDE, TOOL_CRIB = ("Bayside Marine Supply", "1201 Velp Ave", "Green Bay", "WI", "54304"), ("Summit City Tool Crib", "2020 Goshen Rd", "Fort Wayne", "IN", "46804")
DARK, OAK, STEEL = (48, 44, 42), (104, 74, 46), (86, 90, 96)  # what lies under a page when the driver takes its picture

WEEK: dict[str, dict[str, Any]] = {
    # ---- Midvale: the third sheet of a carbon set, violet and never quite inside the boxes
    "midvale_1": bol("midvale", "M 40771", "604-117910", "2026-12-07", GLF, "prepaid", "GL-21150", [
        row(2, "SKD", 2, "Machinery parts, shafts", 2640, PARTS), row(1, "PLT", 12, "Pumps, gear type", 780, PUMPS)], driver="T. Banks",
        wear=lambda p: paper(p, [], 1.1, (0.5,), seed=81, tone=(255, 240, 236))),
    "midvale_2": bol("midvale", "M 40778", "604-117926", "2026-12-08", SUMMIT, "collect", "SBP-7702", [
        row(1, "SKD", 1, "Machinery parts, pulley", 465, PARTS)], wear=lambda p: phone(p, folds=(0.33, 0.66), seed=82, desk=STEEL, tone=(255, 238, 232))),
    "midvale_3": bol("midvale", "M 40783", "604-117958", "2026-12-09", TOOL_CRIB, "prepaid", "SCT-1190", [
        row(3, "PLT", 30, "Machinery parts, flanges", 4110, PARTS), row(2, "PLT", 60, "Bolts, steel, in boxes", 2980, BOLTS)], total_weight=7190, status=HOLD, flags=("weight_total",),
        wear=lambda p: paper(p, [stamp(0.6, 0.7, "RECEIVED\nDEC 09 2026", "blue", 7)], -1.6, seed=83, tone=(255, 240, 236))),
    "midvale_4": bol("midvale", "M 40790", "604-118004", "2026-12-10", ("Buckeye Pump Service", "1290 Parsons Ave", "Columbus", "OH", "43207"), "prepaid", "BPS-552", [
        row(2, "CRATE", 2, "Pumps, power, rebuilt", 1890, PUMPS)], signed=1, status=HOLD, flags=("driver_count",), driver="K. Lindqvist",
        wear=lambda p: phone(p, folds=(-0.5,), seed=84, desk=OAK, tone=(255, 238, 232), turn=-0.6)),
    "midvale_5": bol("midvale", "M 40796", "604-118061", "2026-12-11", BLUE, "prepaid", "BRG-400098", [
        row(1, "SKD", 1, "Machinery parts, conveyor rollers", 1320, PARTS), row(1, "PLT", 20, "Hand tools, pullers", 410, TOOLS), row(2, "PLT", 80, "Nuts and washers, steel", 3050, BOLTS)],
        wear=lambda p: paper(p, [ring(0.12, 0.6)], 0.9, (0.33, 0.66), seed=85, tone=(255, 240, 236))),
    # ---- filled in with a pen, by people who have done it a thousand times
    "ferris_1": bol("hand", "0288", "604-117933", "2026-12-08", ("Capitol Pump & Well", "2211 Seminole Hwy", "Madison", "WI", "53713"), "collect", "CPW-097", [
        row(1, "CRATE", 1, "Pump, rebuilt", 340, PUMPS)], ship_from=SHIPPERS["ferris"], font="Kalam", status=HOLD, flags=("payer_not_found",), wear=lambda p: phone(p, seed=86, desk=OAK)),
    "ferris_2": bol("hand", "0291", "604-117990", "2026-12-10", GLF, "collect", "GL-21177", [
        row(2, "SKD", 2, "Pumps", 910, PUMPS), row(1, "PLT", 9, "Machinery parts", 655, PARTS)], ship_from=SHIPPERS["ferris"], font="Kalam", wear=lambda p: phone(p, folds=(0.5,), seed=87, desk=DARK, turn=-0.7)),
    "ferris_3": bol("hand", "0296", "604-118733", "2026-12-14", SUMMIT, "collect", "SBP-7739", [
        row(1, "PLT", 4, "Machinery parts", 520, PARTS)], ship_from=SHIPPERS["ferris"], font="Kalam", wear=lambda p: paper(p, [ring(0.7, 0.7)], 1.9, (0.33, 0.66), seed=88, tone=(252, 248, 236))),
    "ferris_4": bol("hand", "0301", "604-119790", "2026-12-17", HEART, "collect", "HFR 88161", [
        row(3, "SKD", 3, "Pumps, sump", 1275, PUMPS)], signed=2, status=HOLD, flags=("driver_count",), ship_from=SHIPPERS["ferris"], font="Kalam", wear=lambda p: phone(p, seed=89, desk=STEEL, turn=0.5)),
    "handwritten_2": bol("hand", "1129", "604-117971", "2026-12-09", BLUE, "collect", "BRG-400083", [
        row(4, "PLT", 24, "Machinery parts", 3480, PARTS)], ship_from=("Rock River Castings", "1901 Kishwaukee St", "Rockford", "IL", "61109"), driver="T. Banks", wear=lambda p: paper(p, [pen(0.6, 0.66, "dock 4", 44, "red", 6)], -1.2, seed=90)),
    "handwritten_3": bol("hand", "1138", "604-118118", "2026-12-11", GLF, "collect", "GL-21191", [
        row(1, "SKD", 1, "Machinery parts", 1105, PARTS), row(2, "DRM", 2, "Solvent", 860, SOLVENT)], ship_from=("Rock River Castings", "1901 Kishwaukee St", "Rockford", "IL", "61109"), wear=lambda p: phone(p, folds=(0.5, -0.5), seed=91, desk=DARK, turn=0.6)),
    # ---- the known shippers on the days before
    "harlan_7": bol("harlan", "HTF-0088140", "604-117902", "2026-12-07", BAYSIDE, "prepaid", "BMS-4410", [
        row(2, "PLT", 88, "Hex bolts, stainless, in boxes", 3120, BOLTS), row(1, "PLT", 26, "Hand tools, ratchets", 540, TOOLS)], wear=lambda p: phone(p, [pen(0.55, 0.52, "Bay 12", 46)], seed=92, desk=STEEL)),
    "harlan_8": bol("harlan", "HTF-0088162", "604-117947", "2026-12-08", BLUE, "collect", "BRG-400061", [
        row(5, "PLT", 240, "Anchor bolts, steel, in kegs", 9840, BOLTS)], services=("appointment",), note="Call receiving 816-555-0177 for dock appointment.", driver="T. Banks", wear=lambda p: fax(p, sender="12/08/2026 16:20  HARLAN SHIPPING", seed=21)),
    "harlan_9": bol("harlan", "HTF-0088187", "604-118029", "2026-12-10", ("Three Rivers Industrial", "5120 Illinois Rd", "Fort Wayne", "IN", "46804"), "prepaid", "TRI-5490", [
        row(2, "PLT", 70, "Hand tools, vises", 1960, TOOLS, cls=60), row(1, "PLT", 50, "Rivets, steel, in boxes", 1710, BOLTS)], status=HOLD, flags=("class_differs",), wear=lambda p: paper(p, [stamp(0.62, 0.62, "DOCK 7\nLOADED", "green", -6)], 0.8, seed=93)),
    "prairie_7": bol("prairie", "PC55071", "604-117918", "2026-12-07", PEORIA_PAINT, "prepaid", "PPG-2204", [
        row(1, "PLT", 40, "PAINT", 1760, PAINT, hm=("UN1263", "3", "II")), row(2, "DRM", 2, "PAINT RELATED MATERIAL", 860, SOLVENT, hm=("UN1263", "3", "II"))], phone=CHEM, wear=lambda p: phone(p, folds=(0.5,), seed=94, desk=OAK, turn=-0.5)),
    "prairie_8": bol("prairie", "PC55094", "604-117984", "2026-12-09", HEART, "prepaid", "HFR 88097", [
        row(3, "PLT", 132, "Paint, latex, not regulated", 6010, PAINT), row(1, "PLT", 30, "PAINT", 1310, PAINT, hm=("UN1263", "3", "III"))], status=HOLD, flags=("hazmat_phone",), wear=lambda p: paper(p, [ring(0.7, 0.45)], 1.0, (0.33, 0.66), seed=95)),
    "lakeshore_7": bol("lakeshore", "LS-26-4402", "604-117966", "2026-12-08", BLUE, "prepaid", "BRG-400077", [
        row(6, "CRATE", 6, "Display counters, set up", 1920, DISPLAY, (72, 40, 50)), row(4, "PLT", 60, "Metal shelving, knocked down flat", 4200, SHELVING, (48, 40, 30)), row(1, "PLT", 8, "Sign holders, display", 210, DISPLAY, (48, 40, 38))]),
    "lakeshore_8": bol("lakeshore", "LS-26-4431", "604-118088", "2026-12-11", ("Motor City Sporting", "31555 Plymouth Rd", "Livonia", "MI", "48150"), "prepaid", "MCS-7688", [
        row(3, "CRATE", 3, "Display fixtures, set up", 540, DISPLAY, (60, 48, 60), cls=175)], status=HOLD, flags=("density_class",), wear=lambda p: phone(p, seed=96, desk=DARK, turn=0.8)),
    "corvid_7": bol("corvid", "80043961", "604-117939", "2026-12-08", BLUE, "prepaid", "BRG-400069", [
        row(1, "PLT", 24, "Table lamps", 260, LAMPS, (48, 40, 62)), row(1, "PLT", 28, "Desk lamps", 240, LAMPS, (48, 40, 58)), row(2, "PLT", 36, "Floor lamps", 410, LAMPS, (48, 40, 72)),
        row(2, "PLT", 60, "Storage baskets, household", 540, HOUSE, (48, 40, 70)), row(1, "PLT", 40, "Picture frames, household", 505, HOUSE, (48, 40, 44)), row(1, "PLT", 32, "Kitchen canisters, household", 620, HOUSE, (48, 40, 50)),
        row(1, "PLT", 18, "Mirrors, household", 470, HOUSE, (48, 40, 56)), row(1, "PLT", 50, "Bath accessories, household", 380, HOUSE, (48, 40, 60)), row(1, "PLT", 20, "Rugs, household", 890, HOUSE, (60, 48, 40)),
        row(1, "PLT", 22, "Wall clocks, household", 340, HOUSE, (48, 40, 48)), row(2, "PLT", 48, "Mailboxes and planters, household", 760, HOUSE, (48, 40, 56)), row(1, "PLT", 36, "Lanterns", 310, LAMPS, (48, 40, 52))], driver="K. Lindqvist"),
    "corvid_8": bol("corvid", "80044012", "604-118075", "2026-12-11", ("Ellen Marsh", "902 Ridgewood Dr", "Topeka", "KS", "66614"), "prepaid", "WEB-118804", [
        row(1, "PLT", 6, "Lanterns", 310, LAMPS, (48, 40, 52))], services=("residential", "liftgate"), note="PRIVATE HOME - LIFTGATE NEEDED", wear=lambda p: fax(p, sender="12/11/2026 07:48 CORVID DC4", seed=22)),
    "northlane_7": bol("northlane", "NL-7702104", "604-117923", "2026-12-07", TRI_COUNTY, "third_party", "TCI-4471", [
        row(6, "PLT", 240, "Feed supplements in 50 lb bags", 12300, FEED), row(1, "CRATE", 1, "Pump, irrigation, power", 420, PUMPS)], bill=NORTHLANE, services=("liftgate",), note="Farm store. Liftgate at delivery.", ship_from=("Cedar Valley Nutrition", "1200 Miller Ave SW", "Cedar Rapids", "IA", "52404")),
    "northlane_8": bol("northlane", "NL-7702139", "604-118012", "2026-12-10", ("Key City Machine", "3155 Dodge St", "Dubuque", "IA", "52001"), "third_party", "KCM-8809", [
        row(2, "SKD", 2, "Machinery parts, castings", 2870, PARTS)], bill=TAMARACK, ship_from=("Rock River Castings", "1901 Kishwaukee St", "Rockford", "IL", "61109"), status=HOLD, flags=("customer_on_hold",), wear=lambda p: phone(p, folds=(0.5,), seed=97, desk=STEEL, turn=-0.4)),
}

STACK: dict[str, dict[str, Any]] = {
    "stack_4": bol("harlan", "HTF-0088193", "604-118041", "2026-12-10", SUMMIT, "prepaid", "SBP-7718", [row(1, "PLT", 44, "Hex nuts, steel, in boxes", 1520, BOLTS)], driver="K. Lindqvist"),
    "stack_5": bol("midvale", "M 40792", "604-118044", "2026-12-10", HEART, "prepaid", "HFR 88103", [row(2, "SKD", 2, "Machinery parts, sprockets", 1730, PARTS)], driver="K. Lindqvist"),
    "stack_6": bol("prairie", "PC55103", "604-118047", "2026-12-10", BLUE, "prepaid", "BRG-400091", [row(2, "PLT", 80, "PAINT", 3420, PAINT, hm=("UN1263", "3", "II"))], phone=CHEM, driver="K. Lindqvist"),
    "stack_7": bol("corvid", "80043998", "604-118050", "2026-12-10", ("Twin Ports Home", "4120 Haines Rd", "Duluth", "MN", "55811"), "prepaid", "TPH-0897", [
        row(1, "PLT", 24, "Table lamps", 260, LAMPS, (48, 40, 62)), row(1, "PLT", 20, "Rugs, household", 890, HOUSE, (60, 48, 40))], signed=3, driver="K. Lindqvist", status=HOLD, flags=("driver_count",)),
    "stack_8": bol("northlane", "NL-7702150", "604-118053", "2026-12-10", ("Ozark Water Systems", "2750 W Division St", "Springfield", "MO", "65807"), "third_party", "OWS-5498", [
        row(1, "CRATE", 1, "Pump, turbine, power", 690, PUMPS)], bill=NORTHLANE, ship_from=("Hoosier Flow Products", "6400 W Minnesota St", "Indianapolis", "IN", "46241"), driver="K. Lindqvist"),
}

SCANNED = {"lakeshore": 0.9, "corvid": -1.2}  # layouts that only arrive as scans, with their tilt
KINDS = {"PLT": "pallet", "SKD": "skid", "CRATE": "crate", "DRM": "drum", "CTN": "carton", "BDL": "bundle"}
SERVICES = {"liftgate": "Liftgate", "residential": "Residential", "inside": "Inside delivery", "appointment": "Appointment"}


# ------------------------------------------------------------------ drawing


class Sheet:
    def __init__(self, size=letter):
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=size)
        self.w, self.h = size
        self.pen = "Hand"

    def text(self, x: float, y: float, s: Any, font: str = "Helvetica", size: float = 8.5, right: bool = False, color: Any = 0) -> None:
        """y is measured from the top of the page."""
        self.c.setFillColor(color) if isinstance(color, str) else self.c.setFillGray(color)
        self.c.setFont(font, size)
        (self.c.drawRightString if right else self.c.drawString)(x, self.h - y, str(s))

    def box(self, x: float, y: float, w: float, h: float, fill: float | None = None, line: float = 0.7) -> None:
        self.c.setLineWidth(line)
        self.c.setStrokeGray(0)
        if fill is not None:
            self.c.setFillGray(fill)
        self.c.rect(x, self.h - y - h, w, h, fill=int(fill is not None))

    def rule(self, x1: float, y: float, x2: float, line: float = 0.7) -> None:
        self.c.setLineWidth(line)
        self.c.line(x1, self.h - y, x2, self.h - y)

    def check(self, x: float, y: float, on: bool, label: str, size: float = 8, font: str = "Helvetica") -> None:
        self.box(x, y - 7, 8, 8)
        if on:
            self.text(x + 1.4, y - 0.2, "X", "Helvetica-Bold", 8)
        self.text(x + 12, y, label, font, size)

    def hand(self, x: float, y: float, s: Any, size: float = 17, tilt: float = 2) -> None:
        self.c.saveState()
        self.c.setFillColorRGB(0.08, 0.12, 0.45)
        self.c.setFont(self.pen, size * (1 if self.pen == "Hand" else 0.8))
        self.c.translate(x, self.h - y)
        self.c.rotate(tilt)
        self.c.drawString(0, 0, str(s))
        self.c.restoreState()

    def sticker(self, x: float, y: float, pro: str) -> None:
        """The carrier's PRO label, stuck on by the driver."""
        self.c.saveState()
        self.c.translate(x, self.h - y)
        self.c.rotate(-1.2)
        self.c.setFillColorRGB(1, 0.97, 0.75)
        self.c.setLineWidth(0.5)
        self.c.rect(0, -46, 158, 46, fill=1)
        self.c.setFillGray(0)
        self.c.setFont("Helvetica-Bold", 7)
        self.c.drawString(6, -9, "EXAMPLE MOTOR FREIGHT   PRO")
        code128.Code128(pro.replace("-", ""), barHeight=16, barWidth=0.95).drawOn(self.c, -2, -28)
        self.c.setFont("Helvetica-Bold", 12)
        self.c.drawString(38, -42, pro)
        self.c.restoreState()

    def table(self, x: float, y: float, cols: list[tuple[str, float]], rows: list[list[Any]], font: str = "Helvetica", size: float = 8,
              grid: bool = True, head_fill: float | None = 0.88, min_rows: int = 0, pad: float = 4) -> float:
        """Draws a table and returns where it ends. A cell wraps inside its column."""
        bold = {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold", "Courier": "Courier-Bold"}[font]
        width = sum(w for _, w in cols)
        lead = size * 1.25

        def draw(cells: list[Any], f: str, fill: float | None) -> None:
            nonlocal y
            wrapped = [[p for part in str(c).split("\n") for p in (simpleSplit(part, f, size, w - 6) or [""])] for c, (_, w) in zip(cells, cols)]
            h = max(len(p) for p in wrapped) * lead + pad
            if fill is not None:
                self.box(x, y, width, h, fill)
            cx = x
            for parts, (_, w) in zip(wrapped, cols):
                if grid:
                    self.box(cx, y, w, h)
                for i, p in enumerate(parts):
                    self.text(cx + 3, y + lead * (i + 1) - 1, p, f, size)
                cx += w
            if not grid:
                self.rule(x, y + h, x + width, 0.4)
            y += h

        draw([n for n, _ in cols], bold, head_fill)
        for r in rows + [[""] * len(cols)] * max(0, min_rows - len(rows)):
            draw(r, font, None)
        return y

    def pdf(self) -> bytes:
        self.c.showPage()
        self.c.save()
        return self.buf.getvalue()


def us_date(d: str, style: str = "slash") -> str:
    y, m, day = d.split("-")
    if style == "month":
        return f"{['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][int(m) - 1]} {int(day)}, {y}"
    return f"{m}/{day}/{y}" if style == "slash" else f"{m}-{day}-{y[2:]}"


def dims(r: dict) -> str:
    return " x ".join(map(str, r["dims"])) if r["dims"] else ""


def cls(r: dict) -> str:
    return f"{r['class']:g}"


def address(s: Sheet, x: float, y: float, a: tuple, font: str = "Helvetica", size: float = 9) -> None:
    for i, t in enumerate((a[0], a[1], f"{a[2]}, {a[3]} {a[4]}")):
        s.text(x, y + i * size * 1.3, t, font, size)


def harlan(b: dict) -> bytes:
    s, x, w = Sheet(), 30, 552
    s.text(x, 36, f"Date: {us_date(b['date'])}", size=9)
    s.text(306 - 95, 36, "BILL OF LADING", "Helvetica-Bold", 17)
    s.text(x + w, 36, "Page 1 of 1", size=8, right=True)
    top, half = 46, w / 2
    for i, (title, a) in enumerate((("SHIP FROM", b["from"]), ("SHIP TO", b["to"]), ("THIRD PARTY FREIGHT CHARGES BILL TO:", b["bill"]))):
        y = top + i * 72
        s.box(x, y, half, 72)
        s.box(x, y, half, 12, 0)
        s.text(x + half / 2 - 40, y + 9, title, "Helvetica-Bold", 7.5, color=1)
        if a:
            address(s, x + 6, y + 26, a)
    s.box(x + half, top, half, 72)
    s.text(x + half + 6, top + 14, "Bill of Lading Number:", size=8)
    s.text(x + half + 110, top + 15, b["no"], "Helvetica-Bold", 12)
    code128.Code128(b["no"], barHeight=26, barWidth=0.9).drawOn(s.c, x + half + 20, s.h - top - 56)
    s.box(x + half, top + 72, half, 72)
    s.text(x + half + 6, top + 86, "CARRIER NAME:  Example Motor Freight", size=8.5)
    s.text(x + half + 6, top + 100, "SCAC: EXMF", size=8.5)
    s.text(x + half + 6, top + 114, "Pro number:", size=8.5)
    s.sticker(x + half + 100, top + 92, b["pro"])
    s.box(x + half, top + 144, half, 72)
    s.text(x + half + 6, top + 157, "Freight Charge Terms: (prepaid unless marked otherwise)", size=7.5)
    for i, (t, lab) in enumerate((("prepaid", "Prepaid"), ("collect", "Collect"), ("third_party", "3rd Party"))):
        s.check(x + half + 10 + i * 85, top + 176, b["terms"] == t, lab, 9)
    s.check(x + half + 10, top + 202, False, "Master Bill of Lading: with attached underlying bills", 7.5)
    y = top + 216
    s.box(x, y, w, 26)
    s.text(x + 6, y + 11, "SPECIAL INSTRUCTIONS:", "Helvetica-Bold", 7.5)
    s.text(x + 110, y + 16, b["note"], size=9)
    y = s.table(x, y + 34, [("CUSTOMER ORDER NUMBER", 200), ("# PKGS", 70), ("WEIGHT", 80), ("PALLET/SLIP", 80), ("ADDITIONAL SHIPPER INFO", 122)],
                [[b["po"], sum(r["pieces"] for r in b["rows"]), f"{b['weight']:,}", "Y", ""]], min_rows=2)
    y = s.table(x, y + 10, [("H.U. QTY", 42), ("TYPE", 36), ("PKG QTY", 42), ("TYPE", 36), ("WEIGHT", 58), ("H.M. (X)", 36), ("COMMODITY DESCRIPTION", 202), ("NMFC #", 62), ("CLASS", 38)],
                [[r["units"], r["kind"], r["pieces"], "BX", f"{r['weight']:,}", "", r["what"], f"{r['item']}-{r['sub']}", cls(r)] for r in b["rows"]], min_rows=5)
    s.box(x, y, w, 16, 0.94)
    s.text(x + 6, y + 11, b["units"], "Helvetica-Bold", 9)
    s.text(x + 160, y + 11, f"{b['weight']:,}", "Helvetica-Bold", 9)
    s.text(x + 250, y + 11, "GRAND TOTAL", "Helvetica-Bold", 9)
    s.text(x, y + 34, f"COD Amount: ${b['cod'] or '__________'}", size=8.5)
    y = max(y + 60, 640)
    s.box(x, y, half, 62)
    s.box(x + half, y, half, 62)
    s.text(x + 6, y + 11, "SHIPPER SIGNATURE / DATE", "Helvetica-Bold", 7.5)
    s.hand(x + 40, y + 42, "M. Halloran", 18)
    s.text(x + half + 6, y + 11, "CARRIER SIGNATURE / PICKUP DATE", "Helvetica-Bold", 7.5)
    s.hand(x + half + 14, y + 42, f"{b['driver']}   {us_date(b['date'], 'dash')}", 18)
    s.text(x + half + 150, y + 54, "Handling units received:", size=7)
    s.hand(x + half + 236, y + 56, b["signed"], 20)
    return s.pdf()


def prairie(b: dict) -> bytes:
    s, f, bf = Sheet(), "Times-Roman", "Times-Bold"
    s.text(40, 48, "PRAIRIE COATINGS INC", bf, 18)
    s.text(40, 62, "415 Solvent Way, Des Moines, IA 50313", f, 10)
    s.text(572, 46, "STRAIGHT BILL OF LADING", bf, 14, right=True)
    s.text(572, 60, "Original - Not Negotiable", f, 9, right=True)
    s.text(40, 92, f"Shipper's No.  {b['no']}", bf, 11)
    s.text(230, 92, f"Date  {us_date(b['date'], 'month')}", f, 11)
    s.text(400, 86, "Carrier's No.", f, 9)
    s.sticker(400, 92, b["pro"])
    s.rule(40, 148, 572)
    s.text(40, 164, "CONSIGNED TO", bf, 9)
    address(s, 40, 180, b["to"], f, 11)
    s.text(320, 164, "ROUTE  Example Motor Freight", f, 10)
    s.text(320, 180, f"Customer order  {b['po']}", f, 10)
    s.text(320, 196, f"Freight charges are   {'COLLECT' if b['terms'] == 'collect' else 'PREPAID'}", bf, 10)
    y = s.table(40, 226, [("No. of units", 58), ("HM", 28), ("Kind of package, description of articles, special marks and exceptions", 270), ("NMFC", 72), ("Class", 40), ("Weight (lb)", 64)], [
        [f"{r['units']} {r['kind']}", "X" if r["hm"] else "",
         (f"{r['hm'][0]}, {r['what']}, {r['hm'][1]}, PG {r['hm'][2]}" if r["hm"] and r["hm"][0] else r["what"]) + f"\n({r['pieces']} {'drums' if r['kind'] == 'DRM' else 'cartons'})",
         f"{r['item']} sub {r['sub']}", cls(r), f"{r['weight']:,}"] for r in b["rows"]], f, 10, grid=False, head_fill=None, pad=8)
    s.text(40, y + 18, f"TOTAL   {b['units']} units", bf, 11)
    s.text(568, y + 18, f"{b['weight']:,} lb", bf, 11, right=True)
    y += 50
    if b["note"]:
        s.text(40, y, b["note"], bf, 11)
    y = 520
    s.box(40, y, 532, 40)
    s.text(46, y + 13, "This is to certify that the above named materials are properly classified, described, packaged, marked and labeled, and are in", f, 8.5)
    s.text(46, y + 24, "proper condition for transportation according to the applicable regulations of the Department of Transportation.", f, 8.5)
    s.text(46, y + 36, f"24-hour emergency response telephone:  {b['phone'] or ''}", bf, 9)
    s.text(40, 600, "Shipper", f, 9)
    s.hand(90, 600, "Joan Pruitt", 18)
    s.rule(80, 604, 270)
    s.text(300, 600, "Agent / Driver", f, 9)
    s.hand(372, 600, f"{b['driver']}  {us_date(b['date'], 'dash')}", 18)
    s.rule(365, 604, 572)
    s.text(300, 628, "Units received", f, 9)
    s.hand(376, 630, b["signed"], 20)
    s.rule(365, 632, 420)
    return s.pdf()


def lakeshore(b: dict) -> bytes:
    s, f, bf = Sheet(), "Courier", "Courier-Bold"
    s.text(36, 50, "LAKESHORE STORE FIXTURES LLC", bf, 14)
    s.text(36, 64, "900 HARBOR RD   MILWAUKEE WI 53207", f, 9)
    s.text(576, 50, "BILL OF LADING", bf, 14, right=True)
    s.text(576, 64, f"B/L NO {b['no']}", bf, 10, right=True)
    s.rule(36, 74, 576, 1.5)
    s.text(36, 92, "SHIP TO:", bf, 9)
    for i, t in enumerate((b["to"][0].upper(), b["to"][1].upper(), f"{b['to'][2].upper()} {b['to'][3]} {b['to'][4]}")):
        s.text(100, 92 + 12 * i, t, f, 10)
    s.text(36, 140, f"SHIP DATE {us_date(b['date'])}    CUST PO {b['po']}", f, 10)
    s.text(36, 154, f"FREIGHT TERMS {b['terms'].upper()}    CARRIER EXAMPLE MOTOR FREIGHT", f, 10)
    s.sticker(410, 84, b["pro"])
    y = s.table(36, 172, [("QTY", 30), ("UNIT", 44), ("PCS", 32), ("DESCRIPTION", 178), ("L x W x H (IN)", 92), ("NMFC", 74), ("CLS", 36), ("LBS", 54)],
                [[r["units"], r["kind"], r["pieces"], r["what"].upper(), dims(r), f"{r['item']}-{r['sub']}", cls(r), f"{r['weight']:,}"] for r in b["rows"]], f, 9, grid=False, head_fill=None, pad=6)
    s.text(36, y + 18, f"TOTAL UNITS {b['units']}", bf, 10)
    s.text(576, y + 18, f"TOTAL WEIGHT {b['weight']:,} LBS", bf, 10, right=True)
    if b["note"]:
        s.text(36, y + 44, f"** {b['note']} **", bf, 10)
    s.text(36, 560, "RECEIVED IN GOOD ORDER, SUBJECT TO THE CARRIER'S TARIFF IN EFFECT ON THE DATE OF THIS BILL OF LADING.", f, 7.5)
    s.text(36, 600, "SHIPPER ______________________    DRIVER ______________________   UNITS _______", f, 9)
    s.hand(90, 597, "D. Kowalczyk", 17)
    s.hand(286, 597, b["driver"], 18)
    s.hand(446, 598, b["signed"], 20)
    return s.pdf()


def corvid(b: dict) -> bytes:
    s = Sheet(landscape(letter))
    s.box(28, 24, 736, 28, 0.1)
    s.text(38, 43, "CORVID HOME SUPPLY", "Helvetica-Bold", 15, color=1)
    s.text(754, 43, f"BILL OF LADING  {b['no']}", "Helvetica-Bold", 12, right=True, color=1)
    for i, (t, a) in enumerate((("Ship from", b["from"]), ("Deliver to", b["to"]))):
        x = 28 + i * 200
        s.text(x, 70, t, "Helvetica-Bold", 8)
        address(s, x, 84, a)
    for i, (k, v) in enumerate((("Ship date", us_date(b["date"], "month")), ("Order", b["po"]), ("Freight", b["terms"].capitalize()), ("Carrier", "Example Motor Freight"))):
        s.text(430, 74 + i * 14, k, "Helvetica-Bold", 8.5)
        s.text(485, 74 + i * 14, v, size=8.5)
    s.sticker(604, 62, b["pro"])
    y = s.table(28, 132, [("Ln", 24), ("Units", 38), ("Type", 40), ("Cartons", 48), ("Description", 230), ("Length", 46), ("Width", 42), ("Height", 44), ("NMFC", 60), ("Sub", 32), ("Class", 42), ("Weight lb", 90)],
                [[i, r["units"], r["kind"], r["pieces"], r["what"], *r["dims"], r["item"], r["sub"], cls(r), f"{r['weight']:,}"] for i, r in enumerate(b["rows"], 1)], size=9, pad=5)
    s.text(28, y + 18, f"Total handling units: {b['units']}", "Helvetica-Bold", 10)
    s.text(764, y + 18, f"Total weight: {b['weight']:,} lb", "Helvetica-Bold", 10, right=True)
    s.box(28, y + 32, 736, 26)
    s.text(34, y + 48, f"Delivery instructions:  {b['note']}", size=9)
    s.text(28, 556, "Shipper signature", size=8)
    s.hand(110, 556, "P. Nakamura", 18)
    s.text(300, 556, "Driver signature", size=8)
    s.hand(376, 556, b["driver"], 19)
    s.text(560, 556, "Units loaded", size=8)
    s.hand(622, 558, b["signed"], 21)
    s.rule(28, 562, 764)
    return s.pdf()


def northlane(b: dict) -> bytes:
    s = Sheet()
    s.text(36, 50, "northlane", "Helvetica-Bold", 22, color="#0a6b5d")
    s.text(576, 44, f"Load {b['no']}", "Helvetica-Bold", 13, right=True)
    s.text(576, 58, f"Bill of lading  |  Pickup {us_date(b['date'])}", size=9, right=True)
    for i, (t, a) in enumerate((("PICKUP FROM", b["from"]), ("DELIVER TO", b["to"]), ("SEND FREIGHT BILL TO", b["bill"]))):
        x = 36 + i * 182
        s.text(x, 86, t, "Helvetica-Bold", 7.5, color="#0a6b5d")
        address(s, x, 100, a, size=8.5)
    s.rule(36, 136, 576, 0.4)
    s.text(36, 152, "Terms", "Helvetica-Bold", 8.5)
    s.text(110, 152, "Third party", size=8.5)
    s.text(36, 166, "Reference", "Helvetica-Bold", 8.5)
    s.text(110, 166, f"PO {b['po']}", size=8.5)
    if b["cod"]:
        s.text(36, 180, "C.O.D.", "Helvetica-Bold", 8.5)
        s.text(110, 180, f"${b['cod']:,.2f}", size=8.5)
    s.text(262, 152, "Accessorials", "Helvetica-Bold", 8.5)
    for i, (k, lab) in enumerate(SERVICES.items()):
        s.check(262 + (i % 2) * 74, 168 + (i // 2) * 14, k in b["services"], lab, 7.5)
    s.sticker(412, 144, b["pro"])
    y = s.table(36, 204, [("Handling units", 72), ("Commodity", 196), ("Pieces", 40), ("Dims (in)", 82), ("NMFC", 62), ("Class", 36), ("Weight", 52)],
                [[f"{r['units']} {KINDS[r['kind']]}{'s' if r['units'] > 1 else ''}", r["what"], r["pieces"], dims(r), f"{r['item']}.{r['sub']}", cls(r), f"{r['weight']:,} lb"] for r in b["rows"]],
                size=8.5, grid=False, head_fill=0.93, pad=7)
    s.text(36, y + 18, f"{b['units']} handling units", "Helvetica-Bold", 10)
    s.text(576, y + 18, f"{b['weight']:,} lb", "Helvetica-Bold", 10, right=True)
    if b["note"]:
        s.text(36, y + 44, "Notes", "Helvetica-Bold", 8.5)
        s.text(110, y + 44, b["note"], size=8.5)
    s.text(36, 640, "Driver name and signature", size=7.5)
    s.hand(150, 640, b["driver"], 19)
    s.text(300, 640, "Units picked up", size=7.5)
    s.hand(370, 641, b["signed"], 21)
    s.text(430, 640, "Date", size=7.5)
    s.hand(456, 640, us_date(b["date"], "dash"), 17)
    s.rule(36, 646, 576, 0.4)
    s.text(36, 662, "Northlane Logistics LLC is a broker. Bill all charges to Northlane; do not bill the shipper or consignee.", size=7)
    return s.pdf()


def midvale(b: dict) -> bytes:
    """The third sheet of a carbon set: printed form in gray, typed text in violet, a few points off the boxes."""
    s, ink, f = Sheet(), "#4b3f86", "Courier"
    s.text(40, 48, "MIDVALE MACHINE WORKS", "Times-Bold", 16, color=0.35)
    s.text(40, 62, "77 Foundry St   Peoria, Illinois 61604", "Times-Roman", 10, color=0.35)
    s.text(572, 48, "STRAIGHT BILL OF LADING", "Times-Bold", 12, right=True, color=0.35)
    s.text(572, 62, "COPY 3  -  CARRIER", "Times-Roman", 9, right=True, color=0.35)
    dx, dy = 5, 4  # the paper slipped in the typewriter
    for x, y, w, t, v in ((40, 76, 170, "BILL NO.", b["no"]), (210, 76, 150, "DATE", us_date(b["date"], "dash")), (40, 106, 320, "CONSIGNEE", b["to"][0].upper()), (40, 136, 320, "STREET", b["to"][1].upper()),
                          (40, 166, 320, "DESTINATION", f"{b['to'][2].upper()} {b['to'][3]} {b['to'][4]}"), (40, 196, 160, "CUSTOMER ORDER", b["po"]), (200, 196, 160, "CHARGES", b["terms"].upper()), (360, 166, 212, "ROUTE", "EXAMPLE MOTOR FREIGHT")):
        s.box(x, y, w, 30, line=0.4)
        s.text(x + 3, y + 8, t, "Times-Roman", 6.5, color=0.35)
        s.text(x + 6 + dx, y + 20 + dy, v, f, 10.5, color=ink)
    s.sticker(392, 84, b["pro"])
    cols = [("UNITS", 50), ("KIND", 56), ("PCS", 40), ("ARTICLES", 210), ("NMFC", 74), ("CLASS", 44), ("WEIGHT", 58)]
    y = s.table(40, 242, cols, [], "Times-Roman", 9, min_rows=8, pad=12)
    for i, r in enumerate(b["rows"]):
        x = 40
        for (_, w), v in zip(cols, (r["units"], KINDS[r["kind"]].upper(), r["pieces"], r["what"].upper()[:33], f"{r['item']}-{r['sub']}", cls(r), r["weight"])):
            s.text(x + 5 + dx, 242 + 23.25 * (i + 1) + 13 + dy, v, f, 10, color=ink)
            x += w
    s.text(40, y + 22, "TOTAL UNITS", "Times-Roman", 9, color=0.35)
    s.text(118, y + 25, b["units"], f, 11, color=ink)
    s.text(420, y + 22, "TOTAL LBS", "Times-Roman", 9, color=0.35)
    s.text(490, y + 25, b["weight"], f, 11, color=ink)
    s.text(40, 640, "Shipper", "Times-Roman", 9, color=0.35)
    s.hand(90, 640, "Gus Halvorsen", 19)
    s.text(300, 640, "Driver", "Times-Roman", 9, color=0.35)
    s.hand(336, 640, b["driver"], 19)
    s.text(462, 640, "Units taken", "Times-Roman", 9, color=0.35)
    s.hand(520, 641, b["signed"], 22)
    return s.pdf()


def hand(b: dict) -> bytes:
    """The pad of blank forms every small shipper has, filled in with a pen."""
    s = Sheet()
    s.pen = b["font"]
    s.text(180, 50, "STRAIGHT BILL OF LADING - SHORT FORM", "Helvetica-Bold", 12)
    for t, x, y, x2 in (("Shipper", 40, 90, 330), ("Address", 40, 114, 330), ("City/State/Zip", 40, 138, 330), ("Consignee", 40, 170, 330), ("Address", 40, 194, 330), ("City/State/Zip", 40, 218, 330),
                        ("B/L No.", 350, 90, 572), ("Date", 350, 114, 572), ("P.O. No.", 350, 138, 572), ("Carrier", 350, 218, 572)):
        s.text(x, y, t, size=8)
        s.rule(x + (62 if x == 40 else 44), y + 2, x2, 0.4)
    for (v, x, y) in ((b["from"][0], 106, 89), (b["from"][1], 106, 113), (f"{b['from'][2]} {b['from'][3]} {b['from'][4]}", 106, 137), (b["to"][0], 106, 169), (b["to"][1], 106, 193),
                      (f"{b['to'][2]} {b['to'][3]} {b['to'][4]}", 106, 217), (b["no"], 400, 89), (us_date(b["date"], "dash"), 400, 113), (b["po"], 400, 137), ("Example Motor", 400, 217)):
        s.hand(x, y, v, 17, 0.6)
    s.sticker(400, 150, b["pro"])
    s.text(40, 250, "Freight charges:", "Helvetica-Bold", 8.5)
    s.check(130, 250, False, "Prepaid", 9)
    s.check(200, 250, False, "Collect", 9)
    s.hand(130 if b["terms"] == "prepaid" else 200, 252, "X", 20, 0)
    y = s.table(40, 266, [("NO. UNITS", 60), ("TYPE", 60), ("DESCRIPTION OF ARTICLES", 200), ("NMFC", 82), ("CLASS", 50), ("WEIGHT", 80)], [], min_rows=7, size=9, pad=13)
    for i, r in enumerate(b["rows"]):
        top = 266 + 9 * 1.25 + 13
        for v, x in ((r["units"], 56), (KINDS[r["kind"]], 104), (r["what"], 168), (f"{r['item']}-{r['sub']}", 364), (cls(r), 452), (r["weight"], 506)):
            s.hand(x, top + 18 + i * 24.25, v, 17, 0.5)
    s.text(40, y + 22, "TOTAL UNITS", "Helvetica-Bold", 8.5)
    s.hand(110, y + 24, b["units"], 19)
    s.text(420, y + 22, "TOTAL WEIGHT", "Helvetica-Bold", 8.5)
    s.hand(508, y + 24, b["weight"], 19)
    s.text(40, 640, "Shipper signature", size=8)
    s.hand(116, 640, "Lou Marchetti", 18)
    s.text(300, 640, "Driver", size=8)
    s.hand(334, 640, b["driver"], 19)
    s.text(470, 640, "Units rec'd", size=8)
    s.hand(520, 641, b["signed"], 21)
    return s.pdf()


LAYOUTS = {"harlan": harlan, "prairie": prairie, "lakeshore": lakeshore, "corvid": corvid, "northlane": northlane, "midvale": midvale, "hand": hand}


def delivery_receipt() -> bytes:
    s = Sheet()
    s.text(36, 54, "EXAMPLE MOTOR FREIGHT", "Helvetica-Bold", 16)
    s.text(576, 54, "DELIVERY RECEIPT", "Helvetica-Bold", 14, right=True)
    for i, t in enumerate(("PRO 604-117733      Delivered 12/16/2026  10:42", "Consignee: Gateway Fastener Supply, St. Louis MO", "Pieces delivered: 2 PLT      Exceptions: none")):
        s.text(36, 90 + i * 18, t, size=11)
    s.hand(60, 200, "Received - G. Tate", 22)
    s.text(36, 240, "Signed copy for the carrier's file. This is not a bill of lading and not an invoice.", size=9)
    return s.pdf()


def scan(pdf: bytes, tilt: float) -> bytes:
    return _images_to_pdf(_scan(pdf, rotate=tilt, dpi=130), dpi=130)


def photo(pdf: bytes) -> bytes:
    """A driver's phone picture: paper on a dark clipboard, seen at an angle, with a shadow."""
    import pypdfium2 as pdfium

    page = pdfium.PdfDocument(pdf)[0].render(scale=2.3).to_pil().convert("RGB")
    w, h = page.size
    corners = [(150, 120), (w + 60, 170), (w + 170, h + 90), (90, h + 40)]  # where the page's corners land
    size = (w + 260, h + 200)
    # Solve for the transform that maps the picture back to the page.
    m, v = [], []
    for (x, y), (u, t) in zip(corners, [(0, 0), (w, 0), (w, h), (0, h)]):
        m += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -t * x, -t * y]]
        v += [u, t]
    for i in range(8):  # Gauss-Jordan elimination
        p = max(range(i, 8), key=lambda r: abs(m[r][i]))
        m[i], m[p], v[i], v[p] = m[p], m[i], v[p], v[i]
        d = m[i][i]
        m[i], v[i] = [a / d for a in m[i]], v[i] / d
        for r in range(8):
            if r != i and m[r][i]:
                k = m[r][i]
                m[r], v[r] = [a - k * c for a, c in zip(m[r], m[i])], v[r] - k * v[i]
    paper = page.transform(size, Image.Transform.PERSPECTIVE, v, Image.Resampling.BICUBIC, fillcolor=(52, 46, 41))
    shade = Image.linear_gradient("L").rotate(118, expand=True).crop((100, 100, 245, 245)).resize(size).point(lambda a: 130 + a * 125 // 255)
    out = ImageChops.multiply(paper, Image.merge("RGB", (shade, shade, shade.point(lambda a: a * 93 // 100)))).filter(ImageFilter.GaussianBlur(0.9))
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=78, dpi=(165, 165))
    return buf.getvalue()


# ------------------------------------------------------------------ labels


def label(b: dict) -> dict[str, Any]:
    """What a careful clerk would enter from this page."""
    f: dict[str, Any] = {"header.bol_number": b["no"], "header.pro_number": b["pro"], "header.ship_date": b["date"], "header.payment_terms": b["terms"], "header.po_numbers": b["po"]}
    for who, a in (("shipper", b["from"]), ("consignee", b["to"])):
        f |= {f"header.{who}.{k}": v for k, v in zip(("name", "line1", "city", "state", "postal_code"), a)}
    f |= {f"header.bill_to.{k}": v for k, v in zip(("name", "line1", "city", "state", "postal_code"), b["bill"] or (None,) * 5)}
    f |= {f"header.{k}_delivery": k in b["services"] for k in SERVICES}
    f |= {"header.cod_amount": b["cod"], "header.emergency_phone": b["phone"], "header.total_units": b["units"], "header.total_weight_lb": b["weight"], "header.driver_units": b["signed"]}
    lines = []
    for r in b["rows"]:
        ln = {"units": r["units"], "unit_type": KINDS[r["kind"]], "weight_lb": r["weight"], "nmfc_item": r["item"], "nmfc_sub": r["sub"], "freight_class": r["class"], "hazmat": bool(r["hm"])}
        if b["layout"] != "hand":
            ln["pieces"] = r["pieces"]
        shows_dims = b["layout"] in ("lakeshore", "corvid", "northlane")
        ln |= dict(zip(("length_in", "width_in", "height_in"), r["dims"] if r["dims"] and shows_dims else (None,) * 3))
        ln |= dict(zip(("un_number", "hazard_class", "packing_group"), (v or None for v in r["hm"] or (None,) * 3)))
        lines.append(ln)
    out = {"document_type": "bill_of_lading", "status": b["status"], "fields": f, "lines": lines}
    if b["flags"]:
        out["flags_include"] = list(b["flags"])
    every = {"weight_total", "units_total", "driver_count", "class_differs", "density_class", "hazmat_phone", "hazmat_details", "customer_on_hold",
             "payer_not_found", "delivery_terminal_not_found", "item_not_found", "extreme_length", "duplicate_bol"}
    out["flags_exclude"] = sorted(every - set(b["flags"]))
    return out


def morning_stack(draw: dict[str, bytes]) -> tuple[bytes, list[str]]:
    """Five bills from five shippers, scanned in one go before the first coffee."""
    names = ["stack_4", "stack_5", "stack_6", "stack_7", "stack_8"]
    return paper(join(*(draw[n] for n in names)), {1: [stamp(0.62, 0.7, "TERMINAL RFD\nDEC 10 2026", "blue", 5)], 3: [ring(0.7, 0.5)], 4: [pen(0.1, 0.62, "2 doors", 44, "red", 5)]}, 0.9, seed=98), names


def build() -> tuple[dict[str, bytes], list[dict]]:
    files: dict[str, bytes] = {}
    cases: list[dict] = []
    all_of = SHIPMENTS | WEEK | STACK
    draw = {k: LAYOUTS[b["layout"]](b) for k, b in all_of.items()}
    for k, b in all_of.items():
        if k.startswith("stack_"):  # they come inside a stack
            continue
        if k == "photo":
            files["driver_photo.jpg"] = photo(draw[k])
            cases.append({"id": "driver-photo", "file": "docs/driver_photo.jpg", "expect": label(b)})
            continue
        if b["wear"]:
            data = b["wear"](draw[k])
            name = k + (".pdf" if data[:2] == b"%P" else ".jpg")
            files[name] = data
            cases.append({"id": k.replace("_", "-"), "file": f"docs/{name}", "expect": label(b)})
            continue
        tilt = -1.7 if k == "handwritten" else SCANNED.get(b["layout"])
        name = f"{k}.pdf"
        files[name] = draw[k] if tilt is None else scan(draw[k], tilt * (1 if ord(k[-1]) % 2 else -0.6))
        cases.append({"id": k.replace("_", "-"), "file": f"docs/{name}", "expect": label(b)})
    files["terminal_stack.pdf"] = scan(join(draw["stack_1"], delivery_receipt(), draw["stack_2"], draw["stack_3"]), 0.7)
    cases.append({"id": "terminal-stack", "file": "docs/terminal_stack.pdf", "expect": {"documents": [label(SHIPMENTS[f"stack_{i}"]) for i in (1, 2, 3)]}})
    files["morning_stack.pdf"], names = morning_stack(draw)
    cases.append({"id": "morning-stack", "file": "docs/morning_stack.pdf", "expect": {"documents": [label(STACK[n]) for n in names]}})
    files["harlan_1_again.pdf"] = scan(draw["harlan_1"], 1.5)
    again = label(SHIPMENTS["harlan_1"])
    again |= {"status": HOLD, "flags_include": ["duplicate_bol"], "flags_exclude": [c for c in again["flags_exclude"] if c != "duplicate_bol"]}
    cases.append({"id": "second-scan-of-harlan-1", "file": "docs/harlan_1_again.pdf", "expect": again})
    files["delivery_receipt.pdf"] = scan(delivery_receipt(), -1)
    cases.append({"id": "delivery-receipt", "file": "docs/delivery_receipt.pdf", "expect": {"status": "ignored"}})
    return files, cases


def service_points() -> str:
    days = {"DLH": 2, "SGF": 2, "FSD": 2, "EVV": 2, "GRB": 2, "SDF": 2, "CVG": 2, "CMH": 2, "DTW": 2, "GRR": 2, "TOP": 2}
    return "zip,terminal,transit_days\n" + "".join(f"{z},{t},{days.get(t, 1)}\n" for z, t in sorted(SERVED.items()))


if __name__ == "__main__":
    files, cases = build()
    (ROOT / "docs").mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (ROOT / "docs" / name).write_bytes(data)

    class Plain(yaml.SafeDumper):
        def ignore_aliases(self, data: Any) -> bool:
            return True

    head = ("# Made by eval/make_bol_set.py: change it there.\n"
            "# intakeflow eval -c src/intakeflow/templates/bill_of_lading/config.yaml --cases eval/packs/bill_of_lading/cases.yaml\n")
    (ROOT / "cases.yaml").write_text(head + yaml.dump({"as_of": "2026-12-18", "cases": cases}, Dumper=Plain, sort_keys=False, width=200, default_flow_style=None))
    (HERE.parent / "src/intakeflow/templates/bill_of_lading/reference/service_points.csv").write_text(service_points())
    print("wrote", len(files), "files")
