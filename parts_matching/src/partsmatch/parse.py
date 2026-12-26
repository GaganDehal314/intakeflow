"""Turns a line of a request, or an item record, into facts.

    'HHCS 3/8-16X1 GR8 YZ'  ->  screw: hex cap screw, 3/8, 16, 1, grade 8, steel, yellow zinc

What is not understood is kept in `unread`. That list is as important as the facts: an unread word may be the one
that decides the item, so nothing is accepted on its description while a word is unread.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from .families import Family, Phrase, Rulebook
from .sizes import READERS, TELLS, USED, WORDS_FIRST, derive, grade, pressure


@dataclass
class Part:
    text: str
    family: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)
    assumed: dict[str, Any] = field(default_factory=dict)  # not written, taken from a standard or an instruction
    usual: set[str] = field(default_factory=set)  # assumed because it is the usual one, though others exist
    brand: str | None = None
    unread: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)  # the text contradicts itself
    used: list[str] = field(default_factory=list)  # reviewers' instructions that were applied

    def words(self) -> set[str]:
        return self._words

    @cached_property
    def _words(self) -> set[str]:
        text = clean(self.text)
        return set(re.findall(r"[A-Z0-9]+", text)) | {w.strip(".-/#+=&@%") for w in text.split()}


WHOLE = {w: str(n) for n, w in enumerate("ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE".split(), 1)} | {"A": "1", "AN": "1"}
TOP = {"": "1", **WHOLE}
PIECE = r"(?:(?:ONE|A)[\s-]+)?(?:HALF(?!\s+(?:LINK|COUPLING|CPLG|ROUND|MOON|KEY|THREAD|NUT)))|(?:(?:ONE|THREE|A)[\s-]+)?QUARTERS?(?!\s+TURN)|(?:ONE|THREE|FIVE|SEVEN|AN)[\s-]+EIGHTHS?|(?:ONE|THREE|FIVE|SEVEN|NINE|ELEVEN|THIRTEEN|FIFTEEN)[\s-]+SIXTEENTHS?"
AND_A_HALF = re.compile(rf"(?<![A-Z0-9])(?:(\d{{1,2}}|{'|'.join(WHOLE)})[\s-]+)?(?:(INCH|FOOT|FT|IN)\s+)?AND\s+({PIECE})(?![A-Z])")
SPOKEN = re.compile(rf"(?<![A-Z0-9])({PIECE})(?![A-Z])")


def _piece(words: str) -> str:
    """'THREE EIGHTHS' -> '3/8'."""
    first, last = (["", *re.split(r"[\s-]+", words)])[-2:]
    under = {"HALF": 2, "QUARTER": 4, "EIGHTH": 8, "SIXTEENTH": 16}[last.rstrip("S") if last != "HALF" else last]
    return f"{ {'ELEVEN': 11, 'THIRTEEN': 13, 'FIFTEEN': 15}.get(first) or TOP[first]}/{under}"


def spoken(s: str) -> str:
    """Sizes the way people say them: 'two and a half', 'quarter twenty', 'inch and a quarter', 'number 6', '3 by 4'."""
    s = AND_A_HALF.sub(lambda m: f"{WHOLE.get(m[1] or 'A', m[1])}-{_piece(m[3])}{' ' + m[2] if m[2] else ''}" if m[1] or m[2] else m[0], s)
    s = SPOKEN.sub(lambda m: _piece(m[1]), s)
    s = re.sub(r"(?<![\d/-])1/4[\s-]+(TWENTY|TWENTY[\s-]EIGHT)(?![A-Z])", lambda m: "1/4-20" if m[1] == "TWENTY" else "1/4-28", s)
    s = re.sub(rf"(?<![A-Z0-9])({'|'.join(w for w in WHOLE if len(w) > 2)})(?=[\s-]+(?:INCH|FOOT|FEET|FT|LONG|TOOTH|TEETH)(?![A-Z]))", lambda m: WHOLE[m[1]], s)
    s = re.sub(r"(?<![A-Z0-9])(?:NUMBER|NO)\s+(?=\d{1,2}(?![\d/.]))", "#", s)
    return re.sub(r"(\d\"?(?:\s*(?:INCH|IN|MM))?)\s+BY\s+(?=[\d.])", r"\1 X ", s)


VULGAR = re.compile(r"(\d)\s*([¼-¾⅐-⅞])")


MIXED = re.compile(r"((?:SCH|SCHED|SCHEDULE|CLASS|CL|NO|SIZE)\.?\s*)?(?<![A-WYZ\d/.#-])(?!90\D|45\D)(\d{1,2})\"?\s+(\d{1,2}/(?:2|4|8|16|32|64))(?![\d/-])(?!\s*-)")


def clean(s: Any) -> str:
    s = VULGAR.sub(r"\1 \2", str(s or ""))
    s = unicodedata.normalize("NFKC", s).upper()
    s = s.translate(str.maketrans({"⁄": "/", "″": '"', "”": '"', "“": '"', "×": "X", "’": "'", "′": "'", "–": "-", "—": "-", "‑": "-", "Ø": " ", "Φ": " ", "°": " DEG ", "®": " ", "™": " ", "\u00a0": " "}))
    s = s.replace("''", '"')
    s = re.sub(r"(#?\d+),(?=\d{1,2}(?:\s*MM(?![A-Z])|(?![\dA-Z/-])))", lambda m: m[0] if m[1][0] == "#" else f"{m[1]}.", s)  # M8x1,25, but not #60,12T
    s = MIXED.sub(lambda m: m[0] if m[1] else f"{m[2]}-{m[3]}", s)  # 1 1/4 -> 1-1/4, but not SCH 40 3/4 or 40, 3/4
    s = re.sub(r"[,;:()\[\]{}|_\t\n\r]+", " ", s)
    s = re.sub(r"(?<=[A-Z])\.(?=\s|$)", "", s)  # GR. -> GR
    s = re.sub(r"(?<![A-Z])(INCHE|DEGREE|FOOTER)S(?![A-Z])", lambda m: {"INCHE": "INCH"}.get(m[1], m[1]), re.sub(r"\s+", " ", s))
    s = re.sub(r"(?<![A-Z])FOOTER(?![A-Z])", "FT", s)
    s = spoken(s)
    s = re.sub(r"(?<=[\d\"])\s*X\s*(?=[\d.])", " X ", s)
    return re.sub(r"\s+", " ", s).strip()


PACK = re.compile(r"(?<![A-Z0-9/.-])(?:(\d{1,5})\s*(?:/|PER\s+|PCS?/|PCS PER\s+|EA/)\s*(?:BX|BOX|PK|PKG|PACK|BAG|CTN|CS|CASE)|(?:BX|BOX|PK|PKG|PACK|BAG|CTN|CASE)\s*(?:OF\s*|/\s*)(\d{1,5}))(?![A-Z0-9])")


def holds(when: dict[str, Any], part: Part) -> bool:
    """`maker` is the maker the line names; 63* is any value that begins with 63."""
    def one(have: Any, want: Any) -> bool:
        if isinstance(want, str) and want.endswith("*"):
            return str(have or "").startswith(want[:-1])
        return have == want

    return all(any(one(part.brand if k == "maker" else part.facts.get(k), w) for w in (v if isinstance(v, list) else [v])) for k, v in when.items())


class Reader:
    """Reads texts by a rulebook. `customer` switches on the instructions that belong to one customer."""

    def __init__(self, book: Rulebook, brands: set[str] | None = None):
        self.book = book
        names = {b.upper(): b.upper() for b in brands or set()} | book.brands
        self.brands = [(k, re.compile(rf"(?<![A-Z0-9]){re.escape(k)}(?![A-Z0-9])"), v) for k, v in sorted(names.items(), key=lambda x: -len(x[0])) if k]
        self.known: set[str] = set()
        for _, p, _ in book.names():
            p.needs = self._full(re.split(r"[\s-]+", p.say.upper()))
        self.known = {w for _, p, _ in book.names() for w in p.needs}
        self.all_names = sorted(((p, f, weak) for f, p, weak in book.names()), key=lambda x: (x[2], -len(x[0].say)))
        self.by_need: dict[str, list[int]] = {}  # a name can only be there in any order if this word of it is
        for n, (p, _, _) in enumerate(self.all_names):
            if len(p.needs) > 1 and p.means.get("kind"):
                self.by_need.setdefault(min(p.needs), []).append(n)

    def read(self, text: Any, brand: str | None = None, family: str | None = None, customer: str = "", record: bool = False) -> Part:
        part = Part(str(text or "").strip())
        s = f" {clean(text)} "
        s = PACK.sub(USED, s)
        for word, pattern, name in self.brands:
            if word in s:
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
            part.assumed.update({k: v for k, v in part.facts.items() if k not in before or k in part.assumed})
            part.assumed = {k: v for k, v in part.assumed.items() if k in part.facts}
        part.unread = self._left(s, customer) + stray  # a length on a nut was meant to say something
        return part

    def brand(self, name: str) -> str:
        n = clean(name)
        return next((v for k, p, v in self.brands if k in n and p.search(n)), n)

    # ------------------------------------------------------------------

    def _family(self, s: str, part: Part, hint: str | None, customer: str) -> tuple[str, Family | None]:
        """Which product it is. A name with its words in order comes first, unless more words of another name are there in any order."""
        only = self.book.families.get(hint or "")
        if only is None:
            only = next((self.book.families[n] for pattern, n in TELLS if n in self.book.families and re.search(pattern, s)), None)
        def allowed(p: Phrase, f: Family) -> bool:
            return (only is None or f is only) and (not p.customer or p.customer == customer)

        names = [(p, f, weak) for p, f, weak in self.all_names if p.first in s and allowed(p, f)]
        named = next(((p, f, m) for p, f, weak in names if not weak and (p.means.get("kind") or "kind" not in f.facts) and (m := p.find(s))), None)
        have = re.findall(r"(?<![A-Z0-9/.-])(?:[A-Z]+(?![A-Z0-9])|(?:90|45)(?![\dA-Z/.-]))", s)
        full = self._full(have)
        loose = max(((len(p.needs), p, f) for n in sorted(n for w in full for n in self.by_need.get(w, ())) for p, f, _ in (self.all_names[n],) if p.needs <= full and allowed(p, f)), key=lambda x: x[0], default=None)
        if loose and (named is None or loose[1].needs > named[0].needs):  # LAG SCR ... HEX HD stays a lag screw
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
            general = min(((m.start(), -len(p.say), f.name) for p, f, weak in names if not weak and (m := p.find(s))), default=None)
            found = self.book.families[general[2]] if general else only
            weak_name = next(((p, f, m) for p, f, weak in names if weak and (found is None or f is found) and (m := p.find(s))), None)
            if weak_name:
                p, found, m = weak_name
                s = s[: m.start()] + USED + s[m.end():]
                self._named(part, p)
            if found is None:
                return self._general(s)
            fam = found
        for p in fam.names:  # SCR, BRG: once the product is known, its general names add nothing
            if not p.means:
                s = p.pattern.sub(USED, s) if p.first in s else s
        return s, fam

    @staticmethod
    def _named(part: Part, p: Phrase) -> None:
        part.facts.update({k: v for k, v in p.means.items() if k not in part.facts})
        if p.source:
            part.used.append(p.source)

    def _general(self, s: str) -> tuple[str, Family | None]:
        """BELT alone can be two products: the one whose sizes are in the text."""
        for p, names in self.book.general_names:
            m = p.find(s)
            for n in names if m else ():
                trial: dict[str, Any] = {}
                READERS[self.book.families[n].reads](s, trial, n)
                if m and trial:
                    return s[: m.start()] + USED + s[m.end():], self.book.families[n]
        return s, None

    def _full(self, words: list[str]) -> set[str]:
        short = self.book.short
        one = [w[:-1] if len(w) > 3 and w[-1] == "S" and w not in short and w not in self.known and (w[:-1] in self.known or w[:-1] in short) else w for w in words]
        return {x for w in one for x in short.get(w, w).split()}

    def _words(self, s: str, fam: Family, part: Part, customer: str) -> str:
        phrases = sorted([*fam.words, *fam.ignore], key=lambda p: (-bool(p.source), -len(p.say)))
        for p in phrases:
            if p.customer and p.customer != customer:
                continue
            m = p.find(s)
            while m:
                s = s[: m.start()] + USED + s[m.end():]
                self._add(fam, part, p)
                m = p.find(s)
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
            if part.facts.get(fact) or not holds(a.get("when") or {}, part) or (a.get("records_only") and not record) or (a.get("requests_only") and record) or (a.get("customer") and a["customer"] != customer):
                continue
            part.facts[fact] = part.assumed[fact] = a["value"]
            if a.get("usual") and not record:
                part.usual.add(fact)
            if a.get("source"):
                part.used.append(a["source"])

    def _left(self, s: str, customer: str) -> list[str]:
        out = []
        for w in re.findall(r"[^\s¦\"'*]+", s):
            w = w.strip(".-/#+=&@%")
            if w and w not in self.book.noise and re.search(r"[A-Z0-9]", w):
                out.append(w)
        return out
