"""Decides which item a line means, and says why.

A line ends in one of four ways:
  sure      the item can go on the quote without a person
  confirm   one item is proposed, a person says yes or no
  ask       several items fit; `question` says what the customer has to tell us
  none      nothing in the records fits; the nearest ones are shown with what differs

The rules, in order:
  1. A number settles the item, unless the description contradicts it.
  2. Without a number, the facts have to be complete: everything the record says was said, everything that was said is
     on the record, and no word is left unread.
  3. One fact that disagrees rules an item out, however similar the wording is.
  4. A model may choose among items that fit. It never overrules a fact, and a person confirms its choice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .catalog import Catalog, Hit, Item, code
from .families import Family
from .parse import Part, clean, holds

Status = Literal["sure", "confirm", "ask", "none"]


@dataclass
class Request:
    description: str = ""
    our_number: str = ""  # the number the document gives as ours
    their_number: str = ""  # the customer's or supplier's own number
    maker: str = ""
    maker_number: str = ""
    customer: str = ""
    supplier: str = ""


@dataclass
class Comparison:
    item: Item
    agree: list[str] = field(default_factory=list)
    differ: list[str] = field(default_factory=list)
    unsaid: list[str] = field(default_factory=list)  # on the record, not in the request
    off_record: list[str] = field(default_factory=list)  # in the request, not on the record
    unread: list[str] = field(default_factory=list)  # words of the request that neither we nor the record explain
    record_unread: list[str] = field(default_factory=list)
    other_brand: bool = False
    lacks: list[str] = field(default_factory=list)  # facts without which nothing is certain, missing on either side

    @property
    def fits(self) -> bool:
        return not self.differ

    @property
    def complete(self) -> bool:
        return not (self.differ or self.unsaid or self.off_record or self.unread or self.record_unread or self.other_brand or self.lacks)


@dataclass
class Decision:
    status: Status
    item: Item | None = None
    how: str = ""  # own number, customer number, maker number, cross reference, facts, history, ...
    reason: str = ""
    question: str = ""  # what to ask the customer
    options: list[Item] = field(default_factory=list)
    part: Part = field(default_factory=lambda: Part(""))
    needs_model: bool = False
    differences: dict[str, str] = field(default_factory=dict)  # item number -> what differs, in words
    assumed: list[str] = field(default_factory=list)


def compare(req: Part, it: Item, fam: Family | None) -> Comparison:
    c = Comparison(it)
    rec = it.part
    if req.brand and rec.brand and req.brand != rec.brand:
        c.other_brand = True
    if fam is None or rec.family != req.family:
        if req.family and rec.family:
            c.differ.append("product")
        c.unread = _unexplained(req.unread, rec.words() | set(clean(it.row.get("brand")).split()))
        return c
    for f, spec in fam.facts.items():
        a, b = req.facts.get(f), rec.facts.get(f)
        silent = spec.get("if_silent")
        if silent is not None:
            a, b = a or silent, b or silent
        if a is None and b is None:
            continue
        if a == b:
            c.agree.append(f)
        elif a is None:
            c.unsaid.append(f)
        elif b is None:
            c.off_record.append(f)
        else:
            c.differ.append(f)
    clash = fam.impossible(req.facts, rec.facts)
    if clash:
        c.differ += [f for f in clash if f not in c.differ]
        c.off_record = [f for f in c.off_record if f not in clash]
    for f, spec in fam.facts.items():  # 25x52x15 names the bearing as well as 6205 does
        by = spec.get("settled_by")
        if by and all(b in c.agree for b in by if b != "kind"):
            c.unsaid = [x for x in c.unsaid if x != f and x not in by]
    c.unread = _unexplained(req.unread, rec.words())
    c.record_unread = _unexplained(rec.unread, req.words())
    c.lacks = sorted({*fam.lacks(req.facts), *fam.lacks(rec.facts)})
    return c


def _unexplained(unread: list[str], other: set[str]) -> list[str]:
    """Unread words the other side does not have. A number has to stand there whole: 1/2 is not explained by 1-1/2."""
    return [w for w in unread if w not in other and (re.search(r"\d", w) or not set(re.findall(r"[A-Z]+", w)) <= other)]


class Matcher:
    def __init__(self, catalog: Catalog, bought: dict[str, set[str]] | None = None):
        self.catalog = catalog
        self.book = catalog.book
        self.bought = bought or {}  # customer -> item numbers bought before

    # ------------------------------------------------------------------ words for people

    def _says(self, part: Part, facts: list[str], fam: Family | None) -> str:
        return ", ".join(f"{fam.label(f) if fam else f} {part.facts.get(f) or (fam.facts[f].get('if_silent') if fam else '')}" for f in facts)

    def difference(self, c: Comparison, req: Part, fam: Family | None) -> str:
        if c.differ == ["product"]:
            return "a different product"
        parts = []
        for f in c.differ if fam else ():
            has, wanted = (p.facts.get(f) or fam.facts[f].get("if_silent") for p in (c.item.part, req))
            parts.append(f"{fam.label(f)} {has} instead of {wanted}" if has else f"never {wanted}, by its {' and '.join(fam.label(g) for g in fam.rivals(f, c.item.part.facts))}")
        parts += [f"the {fam.label(f)} is not given" for f in c.lacks if fam and f not in c.unsaid]
        if fam and c.unsaid:
            parts.append(f"not stated in the request: {', '.join(f'{fam.label(f)} {c.item.part.facts[f]}' for f in c.unsaid)}")
        if fam and c.off_record:
            parts.append(f"not on the record: {', '.join(f'{fam.label(f)} {req.facts[f]}' for f in c.off_record)}")
        if c.other_brand:
            parts.append(f"made by {c.item.part.brand}, not {req.brand}")
        if c.record_unread:
            parts.append(f"the record also says {' '.join(c.record_unread)}")
        return "; ".join(parts)

    # ------------------------------------------------------------------ the decision

    def decide(self, r: Request) -> Decision:
        cat = self.catalog
        part = cat.reader.read(r.description, brand=r.maker or None, customer=r.customer)
        if not part.family and (n := r.maker_number or r.our_number or r.their_number):
            # A number can describe the item by itself: 6205-2RS, B68, 40B15.
            alone = cat.reader.read(f"{n} {r.description}", brand=r.maker or None, customer=r.customer)
            if alone.family:
                part = alone
        fam = self.book.families.get(part.family or "")

        for n in (r.maker_number, r.our_number):
            self._add_number(n, part, r)
        hits = self._numbers(r, part)
        if hits:
            d = self._by_number(r, part, fam, hits)
            if d:
                return self._finish(d, part, fam, r.customer)
        d = self._by_facts(r, part, fam) if fam else self._by_words(r, part)
        said = [x for x in (r.our_number, r.their_number, r.maker_number) if x and code(x)]
        if said and d.status == "sure" and not hits and (r.our_number or r.maker_number):
            # They gave a number we do not know. The description fits, but the number may mean something else.
            missing = r.our_number or r.maker_number
            if not self._number_is_description(missing, part, r):
                d.status, d.reason = "confirm", f"the description fits, but the number {missing} is not in your records"
        return self._finish(d, part, fam, r.customer)

    def _add_number(self, number: str, part: Part, r: Request) -> None:
        """'sealed bearing' with 6206-2RS in the part number column: the number carries facts, too."""
        if not number or not part.family:
            return
        alone = self.catalog.reader.read(number, family=part.family, customer=r.customer)
        if alone.unread:
            return
        for k, v in alone.facts.items():
            if k in alone.assumed:
                continue
            old = part.facts.get(k)
            if old is None or k in part.assumed:
                part.facts[k] = v
                part.assumed.pop(k, None)
            elif old != v:
                part.conflicts.append(f"the number {number} says {self.book.families[part.family].label(k)} {v}, the description {old}")

    def _number_is_description(self, number: str, part: Part, r: Request) -> bool:
        """6205-2RS in the part number column says nothing that the facts do not."""
        alone = self.catalog.reader.read(number, brand=r.maker or None, family=part.family, customer=r.customer)
        return bool(alone.facts) and not alone.unread and all(part.facts.get(k) == v for k, v in alone.facts.items() if k not in alone.assumed)

    def _finish(self, d: Decision, part: Part, fam: Family | None, customer: str = "") -> Decision:
        d.part = part
        if fam:
            d.assumed = [f"{fam.label(f)} {part.assumed[f]}" for f in fam.facts if f in part.assumed]
            for a in self.book.ask_always:
                if d.status == "sure" and a.get("family") in (None, fam.name) and a.get("customer") in (None, "", customer) and self._asked(a, part):
                    d.status, d.reason, d.question = "confirm", f"an instruction says to check this: {a['text']}", a.get("question") or ""
                    part.used.append(a["source"])
        if part.conflicts and d.status == "sure":
            d.status, d.reason = "confirm", part.conflicts[0]
        for it in d.options:
            c = compare(part, it, fam)
            d.differences[it.number] = self.difference(c, part, fam)
        return d

    @staticmethod
    def _asked(a: dict[str, Any], part: Part) -> bool:
        if a.get("fact") and part.facts.get(a["fact"]) and a["fact"] not in part.assumed:
            return False
        return holds(a.get("when") or {}, part)

    # ------------------------------------------------------------------ by number

    def _numbers(self, r: Request, part: Part) -> list[Hit]:
        cat = self.catalog
        for n in (r.our_number, r.their_number, r.maker_number):
            if n and (h := cat.by_number(n, r.customer, r.supplier, part.brand)):
                return h
        for n in cat.numbers_in(r.description):
            if h := cat.by_number(n, r.customer, r.supplier, part.brand):
                return h
        for w in r.description.split():  # the customer's own number inside the description
            k = (r.customer, code(w))
            if k in cat.customer_numbers and cat.customer_numbers[k] in cat.items:
                return [Hit(cat.items[cat.customer_numbers[k]], "customer number", w)]
        return []

    def _by_number(self, r: Request, part: Part, fam: Family | None, hits: list[Hit]) -> Decision | None:
        found = {h.item.number: h for h in hits}
        checked = [(h, compare(part, h.item, fam)) for h in found.values()]
        for h, c in checked:
            c.unread = [w for w in c.unread if code(w) not in code(h.said)]
        good = [(h, c) for h, c in checked if c.fits and not c.other_brand]
        if not good:
            h, c = checked[0]
            why = self.difference(c, part, fam)
            options = [h.item] + [i for i in self._fitting(part, fam) if i.number != h.item.number][:4]
            return Decision("ask", how=h.how, reason=f"{h.how} {h.said} is {h.item.number}, but the description disagrees: {why}",
                            question=f"You gave the number {h.said} with a description of something else. Which one is right?", options=options)
        if len(good) == 1:
            h, c = good[0]
            if h.how == "former number":
                return Decision("confirm", h.item, h.how, f"{h.said} is the former number of {h.item.number}", options=[h.item])
            if h.how == "cross reference" and not (c.agree or c.unread == []):
                return Decision("confirm", h.item, h.how, f"{h.said} is another seller's number for it", options=[h.item])
            given = code(h.said) in {code(x) for x in (r.our_number, r.their_number, r.maker_number)}
            if c.off_record or part.unread and c.unread and r.description and h.how != "own number" and (fam or not given):
                extra = self._says(part, c.off_record, fam) or " ".join(c.unread)
                return Decision("confirm", h.item, h.how, f"the number fits, but the request also says: {extra}", options=[h.item])
            return Decision("sure", h.item, h.how, f"{h.how} {h.said}", options=[h.item])
        items = [h.item for h, _ in good]
        exact = [h for h, c in good if c.complete]
        if len(exact) == 1:
            return Decision("sure", exact[0].item, exact[0].how, f"{exact[0].how} {exact[0].said}, and the description fits only this one", options=items)
        return Decision("ask", how=good[0][0].how, reason=f"{len(items)} of your items carry the number {good[0][0].said}", options=items[:5], question=self._question(part, items, fam))

    # ------------------------------------------------------------------ by facts

    def _fitting(self, part: Part, fam: Family | None) -> list[Item]:
        if not fam or not part.facts:
            return []
        ids = self.catalog.by_facts(fam.name, part.facts)
        out = [c for n in sorted(ids) if (c := compare(part, self.catalog.items[n], fam)).fits]
        return [c.item for c in sorted(out, key=lambda c: (c.other_brand, len(c.off_record) + len(c.record_unread) + len(c.unread), len(c.unsaid)))]

    def _by_facts(self, r: Request, part: Part, fam: Family) -> Decision:
        cat = self.catalog
        items = self._fitting(part, fam)
        if not items and part.usual:  # the usual one is not in stock: what fits without that assumption?
            bare = replace(part, facts={k: v for k, v in part.facts.items() if k not in part.usual}, assumed={k: v for k, v in part.assumed.items() if k not in part.usual}, usual=set())
            if self._fitting(bare, fam):
                return self._by_facts(r, bare, fam)
        own_brand = [i for i in items if not (part.brand and i.part.brand and i.part.brand != part.brand)]
        if not items:
            near = cat.closest(part)
            return Decision("none", reason="nothing in your records has all of this", options=near)
        if not own_brand:
            return Decision("ask", how="facts", reason=f"they ask for {part.brand}; you stock the same from {', '.join(sorted({str(i.part.brand) for i in items[:5]}))}",
                            question=f"Would you accept {' or '.join(sorted({str(i.part.brand) for i in items[:5]}))} instead of {part.brand}?", options=items[:5])
        items = own_brand
        checked = [compare(part, i, fam) for i in items]
        full = [c for c in checked if c.complete]
        if len(full) == 1 and not part.conflicts and part.usual:
            bare = replace(part, facts={k: v for k, v in part.facts.items() if k not in part.usual}, usual=set())
            others = [i for i in self._fitting(bare, fam) if i.number != full[0].item.number and not (part.brand and i.part.brand and i.part.brand != part.brand)]
            if others:
                said = self._says(part, [f for f in fam.facts if f in part.usual], fam)
                return Decision("confirm", full[0].item, "facts", f"the request does not say it: {said} is the usual one, but you also have others", question=self._question(bare, [full[0].item, *others], fam), options=[full[0].item, *others][:8])
        if len(full) == 1 and not part.conflicts:
            return Decision("sure", full[0].item, "facts", "every fact agrees: " + fam.describe(part.facts), options=[full[0].item])
        if len(full) > 1:
            makers = {c.item.part.brand for c in full}
            if len(makers) > 1:
                return self._history(r, part, Decision("ask", how="facts", reason="the same item from several makers", question="Do you want a particular maker?", options=[c.item for c in full][:5]))
            return self._history(r, part, Decision("ask", how="facts", reason=f"your records hold this item {len(full)} times: {', '.join(c.item.number for c in full[:4])}", options=[c.item for c in full][:5]))
        words = sorted({w for c in checked for w in c.unread}) if all(c.unread for c in checked) else []
        # Too little to go by: a size and nothing else fits half the shelf.
        if len(items) == 1:
            c = checked[0]
            why = []
            if c.unsaid:
                why.append(f"the request does not say {self._labels(c.unsaid, fam)}; the only one you have is {self._says(c.item.part, c.unsaid, fam)}")
            if c.off_record:
                why.append(f"your record does not say {self._says(part, c.off_record, fam)}")
            if c.record_unread:
                why.append(f"your record also says {' '.join(c.record_unread)}")
            if c.unread:
                why.append(f"not understood: {' '.join(c.unread)}")
            if c.lacks and not c.unsaid:
                why.append(f"the {self._labels(c.lacks, fam)} is not given")
            return Decision("confirm", c.item, "facts", "; ".join(why) or "please confirm", question=self._question(part, items, fam) if c.unsaid else "", options=items, needs_model=bool(c.unread) and not c.unsaid)
        q = self._question(part, items, fam)
        reason = f"{len(items)} of your items fit what they wrote"
        if words:
            reason += f"; not understood: {' '.join(words)}"
        return self._history(r, part, Decision("ask", how="facts", reason=reason, question=q, options=items[:8], needs_model=bool(words) and len(items) <= 8))

    def _labels(self, facts: list[str], fam: Family) -> str:
        return " or ".join(fam.label(f) for f in facts)

    def _question(self, part: Part, items: list[Item], fam: Family | None) -> str:
        """Asks for the facts in which the fitting items differ, with the choices in stock."""
        if not fam:
            return ""
        out = []
        for f, spec in fam.facts.items():
            if part.facts.get(f) or "settled_by" in spec:
                continue
            seen = sorted({str(i.part.facts[f]) for i in items if i.part.facts.get(f)}, key=lambda x: (len(x), x))
            if len(seen) > 1 or (len(items) == 1 and seen and not spec.get("if_silent")):
                have = ", ".join(seen[:6]) + (" and others" if len(seen) > 6 else "")
                out.append(f"{spec['ask']} We have {have}.")
        return " ".join(out[:3])

    def _history(self, r: Request, part: Part, d: Decision) -> Decision:
        """Several fit, and the customer has bought exactly one of them before."""
        before = [i for i in d.options if i.number in self.bought.get(r.customer, ())]
        if len(before) == 1 and not part.conflicts:
            return Decision("confirm", before[0], "history", f"{d.reason}; this customer has bought {before[0].number} before", d.question, d.options)
        return d

    # ------------------------------------------------------------------ no family: words only

    def _by_words(self, r: Request, part: Part) -> Decision:
        text = " ".join(x for x in (r.maker, r.maker_number, r.our_number, r.description) if x)
        near = self.catalog.by_words(text)
        same = [i for i in near if clean(i.description) == clean(r.description)]
        if len(same) == 1:
            return Decision("sure", same[0], "same wording", "the wording is exactly that of the record", options=same)
        if not near:
            return Decision("none", reason="nothing in your records resembles this")
        return Decision("ask", how="words", reason="this kind of product has no instructions yet, so only the wording was compared", options=near, needs_model=True)
