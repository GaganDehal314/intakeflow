"""One very long order, to see where a single reading reaches its limit.

    python eval/make_long_test.py 250 /tmp/long          # an order of 250 lines with its labels
    intakeflow eval -c src/intakeflow/templates/long_orders/config.yaml --cases /tmp/long/cases.yaml --provider anthropic
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml
from make_poc_sets import furnish, long_order


def main(n: int, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    site = ("Northgate College", "75 Campus Way", "Barrie", "ON", "L4M 3X9")
    pdf, expect = long_order("ridgeline", f"RWI-9{n:04d}", "2026-12-14", "2027-05-10", "Q-89000", "Northgate College, all floors", site, furnish(90, n, 48, "N"))
    (out / f"order_{n}.pdf").write_bytes(pdf)
    cases = {"as_of": "2026-12-18", "cases": [{"id": f"order-{n}", "file": f"order_{n}.pdf", "expect": {**expect, "line_key": "line_number"}}]}
    (out / "cases.yaml").write_text(yaml.safe_dump(cases, sort_keys=False, allow_unicode=True), encoding="utf-8")


if __name__ == "__main__":
    main(int(sys.argv[1]), Path(sys.argv[2]))
