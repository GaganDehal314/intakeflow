"""The company's item records, read once and indexed so that a line is matched in milliseconds.

Three ways to find an item: by a number (its own, the maker's, a customer's, a competitor's, an old one), by its facts,
and, for what no family covers, by its words.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .families import Rulebook
from .parse import Part, Reader, clean

Row = dict[str, Any]


def code(v: Any) -> str:
    """6205-2RS/C3 and 6205 2rs c3 are the same number."""
    return re.sub(r"[^A-Z0-9]", "", clean(v))


@dataclass
class Item:
    number: str
    row: Row
    part: Part

    @property
    def description(self) -> str:
        return str(self.row.get("description") or "")


MEASURE = re.compile(r"\d{1,5}(?:[./X-]\d{1,4})*(?:ML|CL|L|LTR|MM|CM|M|IN|INCH|FT|KG|G|MG|LB|LBS|OZ|V|VAC|VDC|W|KW|A|HZ|RPM|PSI|BAR|MPA|KPA|PCS?|PK|T|DEG|C|F|UM|K|GAL|HP|NM)")


@dataclass
class Hit:
    item: Item
    how: str  # own number | customer number | maker number | cross reference | former number
    said: str  # the number as the document has it
    note: str = ""


@dataclass
class Catalog:
    book: Rulebook
    items: dict[str, Item] = field(default_factory=dict)

    @classmethod
    def build(cls, rows: Iterable[Row], book: Rulebook, customer_items: Iterable[Row] = (), cross_references: Iterable[Row] = (), supplier_items: Iterable[Row] = ()) -> Catalog:
        rows = list(rows)
        c = cls(book)
        c.reader = Reader(book, {str(r["brand"]) for r in rows if r.get("brand")})
        for r in rows:
            number = str(r["item_number"])
            c.items[number] = Item(number, r, c.reader.read(r.get("description"), brand=r.get("brand"), family=r.get("family"), record=True))
        c._index(customer_items, cross_references, supplier_items)
        return c

    reader: Reader = field(init=False, repr=False)

    def _index(self, customer_items: Iterable[Row], cross_references: Iterable[Row], supplier_items: Iterable[Row]) -> None:
        self.numbers: dict[str, list[tuple[str, str]]] = defaultdict(list)  # code -> (item number, how)
        self.by_fact: dict[tuple[str, str, Any], set[str]] = defaultdict(set)
        self.by_family: dict[str, set[str]] = defaultdict(set)
        self.by_word: dict[str, set[str]] = defaultdict(set)
        for n, it in self.items.items():
            for col, how in (("item_number", "own number"), ("manufacturer_part_number", "maker number"), ("former_number", "former number")):
                for v in str(it.row.get(col) or "").split("|"):
                    if k := code(v):
                        self.numbers[k].append((n, how))
            fam = it.part.family
            if fam:
                self.by_family[fam].add(n)
                for f, v in it.part.facts.items():
                    self.by_fact[fam, f, v].add(n)
            for w in it.part.words() | set(re.findall(r"[A-Z0-9]+", clean(it.row.get("brand")))):
                self.by_word[w].add(n)
        self.customer_numbers: dict[tuple[str, str], str] = {}
        for r in customer_items:
            self.customer_numbers[str(r["customer_id"]), code(r["customer_part_number"])] = str(r["item_number"])
        self.supplier_numbers: dict[tuple[str, str], str] = {}
        for r in supplier_items:
            self.supplier_numbers[str(r["supplier_id"]), code(r["supplier_part_number"])] = str(r["item_number"])
        for r in cross_references:  # competitors' numbers for the same article
            if str(r["item_number"]) in self.items:
                self.numbers[code(r["their_number"])].append((str(r["item_number"]), "cross reference"))

    # ------------------------------------------------------------------ finding

    def weak(self, k: str) -> bool:
        """Too short or too plain to stand for one article: 6205, 3/8, 100."""
        return len(k) < 5 or (k.isdigit() and len(k) < 7)

    def by_number(self, said: Any, customer: str = "", supplier: str = "", brand: str | None = None) -> list[Hit]:
        k = code(said)
        if not k:
            return []
        for table, who, how in ((self.customer_numbers, customer, "customer number"), (self.supplier_numbers, supplier, "supplier number")):
            n = table.get((who, k)) if who else None
            if n in self.items:
                return [Hit(self.items[n], how, str(said))]
        out, seen = [], set()
        for n, how in self.numbers.get(k, []):
            it = self.items[n]
            if n in seen or (how == "maker number" and self.weak(k) and not (brand and brand == it.part.brand)):
                continue
            seen.add(n)
            out.append(Hit(it, how, str(said)))
        own = [h for h in out if h.how == "own number"]
        return own or out

    def numbers_in(self, text: str) -> list[str]:
        """Words of a description that are a number in the records, longest first."""
        words = clean(text).split()
        found = []
        for size in (4, 3, 2, 1):
            for i in range(len(words) - size + 1):
                run = words[i: i + size]
                if MEASURE.fullmatch("".join(run)):  # 100ML is a volume, even if somebody has an article of that name
                    continue
                k = code(" ".join(run))
                if k in self.numbers and re.search(r"\d", k) and not self.weak(k) and not any(k in code(f) for f in found):
                    if any(h == "own number" or re.search(r"[A-Z]", k) or len(k) > 7 for _, h in self.numbers[k]):
                        found.append(" ".join(run))
        return found

    def by_facts(self, family: str, facts: dict[str, Any]) -> set[str]:
        """Items of the family that contradict none of the facts."""
        ids: set[str] | None = None
        everything = self.by_family.get(family, set())
        spec = self.book.families[family].facts
        for f, v in sorted(facts.items(), key=lambda kv: len(self.by_fact.get((family, kv[0], kv[1]), ()))):
            if f not in spec or "settled_by" in spec[f]:
                continue
            have = self.by_fact.get((family, f, v), set())
            pool = everything if ids is None else ids
            silent = {n for n in pool if f not in self.items[n].part.facts} if len(pool) < 3000 or not have else set()
            ids = (have & pool) | silent
            if not ids:
                return set()
        return ids if ids is not None else set()

    def closest(self, part: Part, limit: int = 5) -> list[Item]:
        """What comes nearest when nothing fits: same family, most facts in common, the important ones first."""
        if not part.family:
            return self.by_words(part.text, limit)
        order = list(self.book.families[part.family].facts)
        score: Counter[str] = Counter()
        for f, v in part.facts.items():
            w = 1 + 1 / (1 + order.index(f)) if f in order else 1
            for n in self.by_fact.get((part.family, f, v), ()):
                score[n] += w  # type: ignore[assignment]
        best = sorted(score.items(), key=lambda kv: (-kv[1], len(self.items[kv[0]].part.facts), kv[0]))[:limit]
        return [self.items[n] for n, s in best if s >= 0.5 * len(part.facts)]

    def by_words(self, text: str, limit: int = 8) -> list[Item]:
        n = max(len(self.items), 1)
        score: Counter[str] = Counter()
        for w in set(re.findall(r"[A-Z0-9]+", clean(text))) - self.book.noise:
            ids = self.by_word.get(w, ())
            if ids and len(ids) < n / 4 + 20:
                idf = math.log(1 + n / len(ids))
                for i in ids:
                    score[i] += idf  # type: ignore[assignment]
        best = sorted(score.items(), key=lambda kv: (-kv[1] / math.sqrt(5 + len(self.items[kv[0]].part.words())), kv[0]))[: limit * 3]
        return [self.items[i] for i, _ in best[:limit]]

    # ------------------------------------------------------------------ the state of the records

    def health(self) -> dict[str, Any]:
        """What in the records will get in the way of matching: doubles, unread words, missing facts."""
        same: dict[Any, list[str]] = defaultdict(list)
        unread: Counter[str] = Counter()
        no_family, partly = [], []
        for n, it in self.items.items():
            p = it.part
            if not p.family:
                no_family.append(n)
                continue
            if p.unread:
                partly.append(n)
                unread.update(set(p.unread))
            else:
                same[p.family, p.brand, tuple(sorted(p.facts.items()))].append(n)
        return {"items": len(self.items), "families": {f: len(ids) for f, ids in sorted(self.by_family.items(), key=lambda kv: -len(kv[1]))},
                "no_family": no_family, "partly_read": partly, "unread_words": unread.most_common(50), "doubles": [ids for ids in same.values() if len(ids) > 1]}
