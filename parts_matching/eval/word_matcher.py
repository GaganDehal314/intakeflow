"""The same blind lines given to IntakeFlow's own word matcher, for comparison.

    python eval/word_matcher.py heldout

It compares wording (score 0 to 1) and accepts from 0.95 when the runner-up is clearly behind, as in the templates.
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

from blind import HERE
from intakeflow.config import Matcher, load_config
from intakeflow.reference import ReferenceStore, run_matcher

from partsmatch import sample
from partsmatch.cli import setup


def main(which: str) -> Counter:
    company = sample.build()
    with tempfile.TemporaryDirectory() as d:
        cfg = load_config(setup(Path(d) / "t"))
        store = ReferenceStore(cfg)
        store.load()
        m = Matcher.model_validate({"name": "item", "level": "line", "strategies": [{"name": "words", "table": "items", "keys": [{"field": "line.description", "columns": ["description"], "method": "fuzzy"}], "set": {"item_number": "item_number"}}]})
        c: Counter = Counter()
        for r in json.loads((HERE / f"{which}.json").read_text(encoding="utf-8")):
            got = run_matcher(store, m, {"header": {}, "meta": {}, "resolved": {}}, {"description": r["text"]})
            number = got.chosen.row["item_number"] if got.status == "matched" and got.chosen else None
            same = {r["item"], *(k for k, v in company.twins.items() if v == r["item"])}
            c["asked" if not number else "right" if number in same and r["kind"] == "full" else "WRONG"] += 1
    print(which, dict(c))
    return c


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "heldout")
