"""Run every labeled set (eval/cases.yaml and eval/packs/*) and print one table.

    python eval/run_all.py --provider claude_code --record   # real model, and keep its answers
    python eval/run_all.py --replay                          # no model: replay the kept answers
    python eval/run_all.py --provider claude_code --record --replay   # real model, only for documents without a kept answer
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from intakeflow.demo import TEMPLATES, sample_sets
from intakeflow.evaluate import run_eval

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provider", default=None)
    ap.add_argument("--sets", nargs="*", help="only these sets, e.g. invoice import_entry po_core")
    ap.add_argument("--record", action="store_true", help="keep the model's answers next to each set's cases")
    ap.add_argument("--replay", action="store_true", help="use the kept answers instead of a model")
    ap.add_argument("--out", type=Path, default=ROOT / "eval" / "runs")
    a = ap.parse_args()  # --record and --replay together: only documents that have no answer yet go to the model
    logging.basicConfig(level=logging.WARNING)

    reports = {}
    for name, (template, cases) in sample_sets().items():
        if a.sets and name not in a.sets:
            continue
        print(f"\n=== {name}", flush=True)
        kept = cases.with_name("recordings.json")
        reports[name] = run_eval(TEMPLATES / template / "config.yaml", cases, a.out / name, a.provider,
                                 record=kept if a.record else None, replay=kept if a.replay else None)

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
