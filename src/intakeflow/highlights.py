"""Finds where on the page each extracted value sits, so the review screen can point at it."""

from __future__ import annotations

from datetime import date
from typing import Any

from .models import FieldValue, Job
from .pdf import find_boxes
from .scan_words import places


def _spellings(fv: FieldValue) -> list[str]:
    """Texts to search for, most specific first."""
    v = fv.value
    out: list[str] = []
    if isinstance(v, dict):  # an address: its street is the most recognisable part
        out += [str(v[k]) for k in ("line1", "name", "postal_code", "city") if v.get(k)]
    elif isinstance(v, bool) or v is None:
        pass
    elif isinstance(v, (int, float)):
        n = float(v)
        for dec in (2, 3, 4) if n != int(n) else (0, 2, 1):
            if round(n, dec) == n:
                out += [f"{n:,.{dec}f}", f"{n:.{dec}f}"]
        if n < 1 and n != int(n):
            out += [s.lstrip("0") for s in out]  # .38
    else:
        s = str(v)
        try:
            d = date.fromisoformat(s)
            out += [d.strftime(f) for f in ("%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%Y/%m/%d", "%Y-%m-%d", "%d-%b-%y", "%d-%b-%Y",
                                            "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%m-%d-%y", "%m-%d-%Y", "%d.%m.%Y")]
            out += [f"{d.month}/{d.day}/{d.year}", f"{d.month}/{d.day}/{d.year % 100:02d}", f"{d:%b} {d.day}, {d.year}", f"{d:%B} {d.day}, {d.year}"]
        except ValueError:
            out.append(s)
    if fv.evidence and len(fv.evidence) <= 200:
        out.append(fv.evidence)
    return list(dict.fromkeys(t for t in out if t.strip()))


def highlight_boxes(job: Job, pdf: bytes) -> dict[str, Any]:
    if job.document is None:
        return {}
    # Values as first read: a correction is usually not printed on the page.
    doc = job.original or job.document
    first = job.pages[0].index if job.pages else 0
    fields = [(f"header.{k}", fv) for k, fv in doc.header.items()]
    fields += [(f"lines[{i}].{k}", fv) for i, ln in enumerate(doc.lines) for k, fv in ln.items()]
    wanted = [(path, (fv.page - 1) if fv.page else first, t) for path, fv in fields if (t := _spellings(fv))]
    turned = {p.index: p.rotation for p in job.pages}
    return find_boxes(pdf, wanted, turned, lambda page, texts: places(pdf, page, turned.get(page, 0), texts))
