from __future__ import annotations

import pytest

from partsmatch.catalog import Catalog
from partsmatch.decide import Matcher
from partsmatch.families import load_rulebook

ROWS = [
    ("F-1001", "HHCS 3/8-16X1 GR8 YZ", ""), ("F-1002", "HHCS 3/8-16X1-1/4 GR8 YZ", ""), ("F-1003", "HHCS 3/8-24X1 GR8 YZ", ""), ("F-1004", "HHCS 3/8-16X1 GR5 ZP", ""), ("F-1005", "HHCS 3/8-16X1 316SS", ""),
    ("F-1006", "HHCS 3/8-16X1 18-8 SS", ""), ("F-1010", "SHCS 1/4-20X3/4 ALLOY BLK OX", ""), ("F-1011", "SHCS 1/4-20X3/4 18-8 SS", ""), ("F-1020", "SCREW, CAP, HEX HD M10-1.5X40 CL8.8 ZINC", ""),
    ("N-2001", "NUT HEX FIN 3/8-16 GR8 YZ", ""), ("N-2002", "NUT NYL INS LOCK 3/8-16 GR5 ZP", ""), ("W-3001", "WASHER FLAT USS 3/8 ZP", ""), ("W-3002", "WASHER FLAT SAE 3/8 ZP", ""),
    ("B-4001", "BEARING 6205-2RS", "SKF"), ("B-4002", "BEARING 6205 DDU", "NSK"), ("B-4003", "BEARING 6205-ZZ", "NSK"), ("B-4004", "BEARING 6205-2RS C3", "NTN"), ("B-4005", "BEARING 6206-2RS", "SKF"), ("B-4006", "BEARING 6308 ZZ C3", "SKF"),
    ("V-5001", "V-BELT B68", "GATES"), ("V-5002", "V-BELT BX68 COGGED", "GATES"), ("C-6001", "ROLLER CHAIN #40 10FT", ""), ("C-6002", "ROLLER CHAIN 40-2 10FT", ""), ("C-6003", "CONN LINK #40", ""),
    ("P-7001", "ELBOW 90 1/2 150# BLK MI THRD", ""), ("P-7002", "ELBOW 90 1/2 3000# FS THRD", ""), ("P-7003", "ELBOW 90 1/2 150# GALV MI THRD", ""), ("O-8001", "O-RING -214 NBR 70", ""), ("O-8002", "O-RING -214 VITON 75", ""),
    ("X-9001", "TORQUE WRENCH CLICK 1/2 DRIVE 30-150 FT-LB", "PROTO"),
]
MAKER = {"B-4001": "6205-2RSH", "B-4002": "6205DDU", "X-9001": "J6006C"}


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    rows = [{"item_number": n, "description": d, "brand": b, "manufacturer_part_number": MAKER.get(n, "")} for n, d, b in ROWS]
    return Catalog.build(rows, load_rulebook(), customer_items=[{"customer_id": "C1", "customer_part_number": "88-104", "item_number": "F-1001"}],
                         cross_references=[{"their_number": "91247A624", "item_number": "F-1004"}])


@pytest.fixture
def matcher(catalog: Catalog) -> Matcher:
    return Matcher(catalog, {"C1": {"B-4001"}})
