"""Numbers that carry their own check digit: a misread or mistyped one gives itself away, with no model and no lookup.

Used in rules as `check_digit('gstin', header.get('supplier_gstin'))`. Every function takes the number in any
spelling (spaces, dots, dashes) and answers True or False.
"""

from __future__ import annotations

import re
from typing import Any

_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _bare(v: Any) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(v or "").upper())


def ean(v: Any) -> bool:
    """GTIN / EAN / UPC barcodes with 8, 12, 13 or 14 digits."""
    s = _bare(v)
    if not s.isdigit() or len(s) not in (8, 12, 13, 14):
        return False
    total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(reversed(s)))
    return total % 10 == 0


def gstin(v: Any) -> bool:
    """Indian GST registration: state code, PAN, entity number, Z, check character."""
    s = _bare(v)
    if not re.fullmatch(r"[0-3]\d[A-Z]{5}\d{4}[A-Z][1-9A-Z][0-9A-Z][0-9A-Z]", s):
        return False
    total = 0
    for i, c in enumerate(s[:14]):
        q = _ALNUM.index(c) * (2 if i % 2 else 1)
        total += q // 36 + q % 36
    return _ALNUM[(36 - total % 36) % 36] == s[14]


def nif(v: Any) -> bool:
    """Spanish tax number of a person (DNI, NIE) or an organisation (the former CIF)."""
    s = _bare(v).removeprefix("ES")
    if re.fullmatch(r"[XYZ]?\d{7,8}[A-Z]", s) and len(s) == 9:
        number = int(s[:-1].replace("X", "0").replace("Y", "1").replace("Z", "2"))
        return "TRWAGMYFPDXBNJZSQVHLCKE"[number % 23] == s[-1]
    if re.fullmatch(r"[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J]", s):
        odd = sum(sum(divmod(int(c) * 2, 10)) for c in s[1:8:2])
        control = (10 - (odd + sum(int(c) for c in s[2:8:2])) % 10) % 10
        return s[-1] in (str(control), "JABCDEFGHI"[control])
    return False


def nit(v: Any) -> bool:
    """Colombian tax number, with its check digit as the last one."""
    s = _bare(v)
    if not s.isdigit() or not 9 <= len(s) <= 10:
        return False
    weights = (3, 7, 13, 17, 19, 23, 29, 37, 41)
    r = sum(int(c) * w for c, w in zip(reversed(s[:-1]), weights)) % 11
    return int(s[-1]) == (r if r < 2 else 11 - r)


def vat_de(v: Any) -> bool:
    """German VAT number: DE and nine digits, ISO 7064 mod 11,10."""
    s = _bare(v).removeprefix("DE")
    if not re.fullmatch(r"[1-9]\d{8}", s):
        return False
    p = 10
    for c in s[:8]:
        p = 2 * ((int(c) + p) % 10 or 10) % 11
    return (11 - p) % 10 == int(s[8])


def vat_it(v: Any) -> bool:
    """Italian VAT number (partita IVA): eleven digits, the last one by the Luhn method."""
    s = _bare(v).removeprefix("IT")
    if not re.fullmatch(r"\d{11}", s):
        return False
    return sum(sum(divmod(int(c) * (2 if i % 2 else 1), 10)) for i, c in enumerate(s)) % 10 == 0


KINDS = {"ean": ean, "gstin": gstin, "nif": nif, "nit": nit, "vat_de": vat_de, "vat_it": vat_it}


def check_digit(kind: str, value: Any) -> bool:
    if kind not in KINDS:
        raise ValueError(f"no check digit named {kind!r}; known: {', '.join(KINDS)}")
    return KINDS[kind](value)
