"""The matcher on a real, public catalog that nobody here wrote: 35,000 items of an industrial supplier in Vietnam.

    python eval/public_catalog.py [--count 3000] [--show 20]

Source: the PyPI package qte-industrial-catalog of QTE Technologies (data CC BY 4.0). It is fetched into eval/public/,
which is never committed. Only its CSV is read; nothing in the package is run.

There are no real requests to go with it, so each tried item is asked for in two ways taken from the catalog itself:
by its title without maker and model number (only words and sizes), and by maker and model number alone.
What counts is that nothing goes to a wrong item without a person.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import re
import tarfile
import time
import urllib.request
from collections import Counter
from pathlib import Path

from partsmatch.catalog import Catalog
from partsmatch.decide import Matcher, Request
from partsmatch.families import load_rulebook

HERE = Path(__file__).parent / "public"
FILE = HERE / "qte.csv"


def fetch() -> None:
    HERE.mkdir(exist_ok=True)
    with urllib.request.urlopen("https://pypi.org/pypi/qte-industrial-catalog/1.0.202611150750/json", timeout=60) as r:
        url = next(u["url"] for u in json.load(r)["urls"] if u["packagetype"] == "sdist")
    with urllib.request.urlopen(url, timeout=300) as r, tarfile.open(fileobj=io.BytesIO(r.read())) as t:
        member = next(m for m in t.getmembers() if m.name.endswith("product-E-15-11-2026.csv"))
        source = t.extractfile(member)
        assert source is not None
        FILE.write_bytes(source.read())


def rows() -> list[dict[str, str]]:
    if not FILE.exists():
        fetch()
    with open(FILE, encoding="utf-8-sig", newline="") as f:
        data = list(csv.reader(f))[1:]
    out = []
    for r in data:  # the last headers are one column off in the file: model number and maker stand in 10 and 11
        out.append({"item_number": f"Q{r[0]}", "description": r[1], "manufacturer_part_number": r[10], "brand": r[11], "title": r[1]})
    return out


def words_only(r: dict[str, str]) -> str:
    text = r["title"]
    for part in (r["brand"], r["manufacturer_part_number"], *re.split(r"[,/ ]+", r["brand"])):
        if len(part) > 1:
            text = re.sub(re.escape(part), " ", text, flags=re.I)
    return " ".join(text.split())


def main(count: int, show: int, families: bool = False) -> dict[str, Counter]:
    data = rows()
    t = time.time()
    cat = Catalog.build(data, load_rulebook())
    print(f"{len(cat.items)} items loaded in {time.time() - t:.0f} s; {sum(1 for i in cat.items.values() if i.part.family)} in a part family")
    m = Matcher(cat, {})
    same_text = Counter(words_only(r).upper() for r in data)
    pool = [r for r in data if r["manufacturer_part_number"] and (not families or cat.items[r["item_number"]].part.family)]
    tried = random.Random(5).sample(pool, min(count, len(pool)))
    count = len(tried)
    result = {"words": Counter(), "number": Counter()}
    t = time.time()
    for r in tried:
        text = words_only(r)
        for how, d in (("words", m.decide(Request(text))), ("number", m.decide(Request("", maker=r["brand"], maker_number=r["manufacturer_part_number"])))):
            offered = {i.number for i in d.options}
            w = ("right" if d.item.number == r["item_number"] else "WRONG") if d.status == "sure" and d.item else "to a person, item offered" if r["item_number"] in offered else "to a person"
            result[how][w] += 1
            if w == "WRONG" and show > 0:
                show -= 1
                print(f"  {how}: {text!r} {r['manufacturer_part_number']!r} -> {d.item.number} {d.item.description!r}, wanted {r['item_number']}; {d.how}: {d.reason}; same wording {same_text[text.upper()]}")
    print(f"{2 * count} requests in {time.time() - t:.0f} s")
    for how, c in result.items():
        print(f"{how}: " + ", ".join(f"{k} {v} ({v / count:.1%})" for k, v in c.most_common()))
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=3000)
    ap.add_argument("--show", type=int, default=20)
    ap.add_argument("--families", action="store_true", help="only items that a part family claims")
    a = ap.parse_args()
    main(a.count, a.show, a.families)
