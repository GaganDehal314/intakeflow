"""Run every labeled set (eval/cases.yaml and eval/packs/*) and print one table.

    python eval/run_all.py --provider claude_code
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from intakeflow.evaluate import run_eval

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provider", default=None)
    ap.add_argument("--sets", nargs="*", help="only these sets, e.g. invoice import_entry po_core")
    ap.add_argument("--out", type=Path, default=ROOT / "eval" / "runs")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)

    sets = {"po_core": ("purchase_order", ROOT / "eval" / "cases.yaml")}
    sets |= {p.parent.name: (p.parent.name, p) for p in sorted((ROOT / "eval" / "packs").glob("*/cases.yaml"))}
    reports = {}
    for name, (template, cases) in sets.items():
        if a.sets and name not in a.sets:
            continue
        print(f"\n=== {name}", flush=True)
        reports[name] = run_eval(ROOT / "src" / "intakeflow" / "templates" / template / "config.yaml", cases, a.out / name, a.provider)

    rows = ["| Set | Checks | Values right | No edits needed | Straight through | Silent errors | Seconds | Est. cost | Cost / document |",
            "|---|---|---|---|---|---|---|---|---|"]
    for name, r in reports.items():
        b = r["summary"]["all"]
        cost = b["cost_usd"]
        rows.append(f"| {name} | {r['checks_passed']}/{r['checks']} | {b['values_right']}/{b['values_checked']} | "
                    f"{b['no_edits_needed']}/{b['documents_read']} | {b['straight_through']}/{b['documents_read']} | {b['silent_errors']} | {r['seconds']} | "
                    + (f"${cost:.3f} | ${cost / max(b['documents'], 1):.3f} |" if cost is not None else " | |"))
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "summary.md").write_text("\n".join(rows) + "\n")
    (a.out / "summary.json").write_text(json.dumps({k: {**r["summary"], "checks": r["checks"], "checks_passed": r["checks_passed"], "seconds": r["seconds"]}
                                                    for k, r in reports.items()}, indent=2))
    print("\n" + "\n".join(rows))


if __name__ == "__main__":
    main()
