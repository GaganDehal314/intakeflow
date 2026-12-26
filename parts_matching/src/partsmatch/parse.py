"""Turns a line of a request, or an item record, into facts.

    'HHCS 3/8-16X1 GR8 YZ'  ->  screw: hex cap screw, 3/8, 16, 1, grade 8, steel, yellow zinc

What is not understood is kept in `unread`. That list is as important as the facts: an unread word may be the one
that decides the item, so nothing is accepted on its description while a word is unread.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .families import Family, Phrase, Rulebook
from .sizes import READERS, TELLS, USED, WORDS_FIRST, derive, grade, pressure


@dataclass
class Part:
    text: str
    family: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)
    assumed: dict[str, Any] = field(default_factory=dict)  # not written, taken from a standard or an instruction
    brand: str | None = None
    unread: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)  # the text contradicts itself
    used: list[str] = field(default_factory=list)  # reviewers' instructions that were applied

    def words(self) -> set[str]:
        text = clean(self.text)
        return set(re.findall(r"[A-Z0-9]+", text)) | {w.strip(".-/#+=&@%") for w in text.split()}


VULGAR = re.compile(r"(\d)\s*([¼-¾⅐-⅞])")


def clean(s: Any) -> str:
    s = VULGAR.sub(r"\1 \2", str(s or ""))
    s = unicodedata.normalize("NFKC", s).upper()
    s = s.translate(str.maketrans({"⁄": "/", "″": '"', "”": '"', "“": '"', "×": "X", "’": "'", "′": "'", "–": "-", "—": "-", "‑": "-", "Ø": " ", "Φ": " ", "°": " DEG ", "®": " ", "™": " ", "\u00a0": " "}))
    s = s.replace("''", '"')
    s = re.sub(r"(?<=\d),(?=\d{1,2}(?!\d))", ".", s)  # M8x1,25
    s = re.sub(r"[,;:()\[\]{}|_\t\n\r]+", " ", s)
    s = re.sub(r"(?<![A-WYZ\d/.#-])(?!90\D|45\D)(\d{1,2})\"?\s+(\d{1,2}/(?:2|4|8|16|32|64))(?![\d/-])(?!\s*-)", r"\1-\2", s)  # 1 1/4 -> 1-1/4
    s = re.sub(r"(?<=[\d\"])\s*X\s*(?=[\d.])", " X ", s)
    s = re.sub(r"(?<=[A-Z])\.(?=\s|$)", "", s)  # GR. -> GR
    return re.sub(r"\s+", " ", s).strip()


PACK = re.compile(r"(?<![A-Z0-9/.-])(?:(\d{1,5})\s*(?:/|PER\s+|PCS?/|PCS PER\s+|EA/)\s*(?:BX|BOX|PK|PKG|PACK|BAG|CTN|CS|CASE)|(?:BX|BOX|PK|PKG|PACK|BAG|CTN|CASE)\s*(?:OF\s*|/\s*)(\d{1,5}))(?![A-Z0-9])")


class Reader:
    """Reads texts by a rulebook. `customer` switches on the instructions that belong to one customer."""

    def __init__(self, book: Rulebook, brands: set[str] | None = None):
        self.book = book
        names = {b.upper(): b.upper() for b in brands or set()} | book.brands
        self.brands = [(re.compile(rf"(?<![A-Z0-9]){re.escape(k)}(?![A-Z0-9])"), v) for k, v in sorted(names.items(), key=lambda x: -len(x[0])) if k]
        for _, p, _ in book.names():
            p.needs = self._full(re.split(r"[\s-]+", p.say.upper()))
        self.all_names = sorted(((p, f, weak) for f, p, weak in book.names()), key=lambda x: (x[2], -len(x[0].say)))

    def read(self, text: Any, brand: str | None = None, family: str | None = None, customer: str = "", record: bool = False) -> Part:
        part = Part(str(text or "").strip())
        s = f" {clean(text)} "
        s = PACK.sub(USED, s)
        for pattern, name in self.brands:
            s, n = pattern.subn(USED, s)
            if n:
                part.brand = name
        if brand:
            part.brand = self.brand(brand)
        s, fam = self._family(s, part, family, customer)
        if fam is None:
            part.unread = [w for w in self._left(s, customer)]
            return part
        part.family = fam.name
        said = dict(part.facts)
        if fam.reads in WORDS_FIRST:
            s = pressure(s, part.facts, fam.name)
            s = self._words(s, fam, part, customer)
            s = READERS[fam.reads](s, part.facts, fam.name)
        else:
            s = READERS[fam.reads](s, part.facts, fam.name)
            if fam.reads in ("thread", "washer size"):
                s = grade(s, part.facts)
            s = self._words(s, fam, part, customer)
        if said.get("kind") and part.facts.get("kind") != said["kind"]:
            part.conflicts.append(f"it says {said['kind']}, but the number is a {part.facts['kind']}")
        stray = [str(part.facts.pop(k)) for k in list(part.facts) if k not in fam.facts and k not in ("pitch", "kind")]
        part.facts = {k: v for k, v in part.facts.items() if k in fam.facts}
        derive(fam.name, part.facts)
        self._assume(fam, part, customer, record)
        if part.assumed:
            before = dict(part.facts)
            derive(fam.name, part.facts)
            part.assumed.update({k: v for k, v in part.facts.items() if k not in before})
        part.unread = self._left(s, customer) + stray  # a length on a nut was meant to say something
        return part

    def brand(self, name: str) -> str:
        n = clean(name)
        return next((v for p, v in self.brands if p.search(n)), n)

    # ------------------------------------------------------------------

    def _family(self, s: str, part: Part, hint: str | None, customer: str) -> tuple[str, Family | None]:
        """Which product it is. A name with its words in order comes first, unless more words of another name are there in any order."""
        only = self.book.families.get(hint or "")
        if only is None:
            only = next((self.book.families[n] for pattern, n in TELLS if n in self.book.families and re.search(pattern, s)), None)
        names = [(p, f, weak) for p, f, weak in self.all_names if (only is None or f is only) and (not p.customer or p.customer == customer)]
        named = next(((p, f, m) for p, f, weak in names if not weak and (p.means.get("kind") or "kind" not in f.facts) and (m := p.pattern.search(s))), None)
        have = re.findall(r"(?<![A-Z0-9/.-])(?:[A-Z]+(?![A-Z0-9])|(?:90|45)(?![\dA-Z/.-]))", s)
        full = self._full(have)
        loose = max(((len(need), p, f) for p, f, _ in names if len(need := p.needs) > 1 and need <= full and p.means.get("kind")), key=lambda x: x[0], default=None)
        if loose and (named is None or loose[0] > len(self._full(re.split(r"[\s-]+", named[0].say.upper())))):
            _, p, fam = loose
            for w in have:
                if self._full([w]) <= p.needs:
                    s = re.sub(rf"(?<![A-Z0-9]){w}(?![A-Z0-9])", USED, s, count=1)
            self._named(part, p)
        elif named:
            p, fam, m = named
            s = s[: m.start()] + USED + s[m.end():]
            self._named(part, p)
        else:  # only a general word: SCREW, NUT, FITTING. The first one in the text is the product, a later one describes it
            general = min(((m.start(), -len(p.say), f.name) for p, f, weak in names if not weak and (m := p.pattern.search(s))), default=None)
            found = self.book.families[general[2]] if general else only
            weak_name = next(((p, f, m) for p, f, weak in names if weak and (found is None or f is found) and (m := p.pattern.search(s))), None)
            if weak_name:
                p, found, m = weak_name
                s = s[: m.start()] + USED + s[m.end():]
                self._named(part, p)
            if found is None:
                return self._general(s)
            fam = found
        for p in fam.names:  # SCR, BRG: once the product is known, its general names add nothing
            if not p.means:
                s = p.pattern.sub(USED, s)
        return s, fam

    @staticmethod
    def _named(part: Part, p: Phrase) -> None:
        part.facts.update({k: v for k, v in p.means.items() if k not in part.facts})
        if p.source:
            part.used.append(p.source)

    def _general(self, s: str) -> tuple[str, Family | None]:
        """BELT alone can be two products: the one whose sizes are in the text."""
        for p, names in self.book.general_names:
            m = p.pattern.search(s)
            for n in names if m else ():
                trial: dict[str, Any] = {}
                READERS[self.book.families[n].reads](s, trial, n)
                if m and trial:
                    return s[: m.start()] + USED + s[m.end():], self.book.families[n]
        return s, None

    def _full(self, words: list[str]) -> set[str]:
        return {x for w in words for x in self.book.short.get(w, w).split()}

    def _words(self, s: str, fam: Family, part: Part, customer: str) -> str:
        phrases = sorted([*fam.words, *fam.ignore], key=lambda p: (-bool(p.source), -len(p.say)))
        for p in phrases:
            if p.customer and p.customer != customer:
                continue
            m = p.pattern.search(s)
            while m:
                s = s[: m.start()] + USED + s[m.end():]
                self._add(fam, part, p)
                m = p.pattern.search(s)
        return s

    def _add(self, fam: Family, part: Part, p: Phrase) -> None:
        for k, v in p.means.items():
            old = part.facts.get(k)
            if old is None:
                part.facts[k] = v
            elif old != v and not (k == "material" and {old, v} in ({"steel", "alloy steel"}, {"steel", "forged steel"})):
                if k == "finish" and "black" in (old, v) and fam.name == "pipe fitting":
                    continue
                part.conflicts.append(f"it gives two values for {fam.label(k)}: {old} and {v}")
            elif old != v and old == "steel":
                part.facts[k] = v
        if p.source:
            part.used.append(p.source)

    def _assume(self, fam: Family, part: Part, customer: str, record: bool) -> None:
        for a in fam.assume:
            fact = a["fact"]
            if part.facts.get(fact) or (a.get("records_only") and not record) or (a.get("requests_only") and record) or (a.get("customer") and a["customer"] != customer):
                continue
            ok = all(part.facts.get(k) in (v if isinstance(v, list) else [v]) for k, v in (a.get("when") or {}).items())
            if ok:
                part.facts[fact] = part.assumed[fact] = a["value"]
                if a.get("source"):
                    part.used.append(a["source"])

    def _left(self, s: str, customer: str) -> list[str]:
        out = []
        for w in re.findall(r"[^\s¦\"'*]+", s):
            w = w.strip(".-/#+=&@%")
            if w and w not in self.book.noise and re.search(r"[A-Z0-9]", w):
                out.append(w)
        return out
