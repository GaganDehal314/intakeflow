"""Putting pages of the same printed form together, by the form alone.

Who sent a document is never asked. What counts is which fixed words are printed where: headings, field names, the
small print. Names and addresses of the parties are left out of the comparison, so two companies using one form land in
one group, and one company using two forms lands in two.

A page may be a little turned, shifted or stretched, as scans and photos are. So a page is first laid over the example
of a form (an affine fit on words both have), and only then compared. The same fit gives the page the coordinates of
the example, which is what lets one set of rules read all of them (zones.py).

Plain Python on purpose: the smallest server runs it without any machine learning package.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .words import DocumentWords, Word, _group
from .zones import norm

SURE, LEAD = 0.5, 0.15  # share of the form that must be found, and how far ahead of the next best form
NEAR = 11.0  # points
MEMBERS = 8  # pages a form's fixed words are drawn from

Label = tuple[str, float, float]  # fixed word, left edge, middle height
Fit = tuple[float, float, float, float, float, float]  # example -> page: x' = a*x + b*y + c, y' = d*x + e*y + f
SAME: Fit = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)


def features(doc: DocumentWords, masked: Iterable[str] = ()) -> list[Label]:
    """Words of the first page that can be part of a form: letters only, and not the name or address of a party."""
    if not doc.lines:
        return []
    first, hide = doc.lines[0].page, set(masked)
    out = []
    for ln in doc.lines:
        for w in ln.words:
            k = norm(w.text)
            if ln.page == first and len(k) >= 3 and not re.search(r"\d", w.text) and k not in hide:
                out.append((k, w.x0, w.mid))
    return out


def party_words(values: dict[str, Any]) -> set[str]:
    """Words of the addresses that were read, to be left out."""
    return {norm(x) for v in values.values() if isinstance(v, dict) for part in v.values() if part for x in str(part).split()} - {""}


def _solve(p: list[tuple[float, float]], q: list[tuple[float, float]]) -> Fit | None:
    """The affine map through three pairs of points, or the least squares one through more."""
    n = len(p)
    sx, sy = sum(a for a, _ in p), sum(b for _, b in p)
    mx, my = sx / n, sy / n
    ux, uy = sum(a for a, _ in q) / n, sum(b for _, b in q) / n
    xx = sum((a - mx) ** 2 for a, _ in p)
    yy = sum((b - my) ** 2 for _, b in p)
    xy = sum((a - mx) * (b - my) for a, b in p)
    det = xx * yy - xy * xy
    if det < 1e4 * n:  # the points lie on one line: nothing holds the other direction
        return None
    out = []
    for i, u in ((0, ux), (1, uy)):
        gx = sum((a - mx) * (t[i] - u) for (a, _), t in zip(p, q))
        gy = sum((b - my) * (t[i] - u) for (_, b), t in zip(p, q))
        a, b = (gx * yy - gy * xy) / det, (gy * xx - gx * xy) / det
        out += [a, b, u - a * mx - b * my]
    return tuple(out)  # type: ignore[return-value]


def _sane(m: Fit) -> bool:
    return 0.6 < m[0] < 1.5 and 0.6 < m[4] < 1.5 and abs(m[1]) < 0.2 and abs(m[3]) < 0.2


def align(form: list[Label], page: list[Label]) -> tuple[float, Fit]:
    """How much of a form is on a page (0 to 1), and how the page lies over it."""
    where: dict[str, list[tuple[float, float]]] = {}
    for k, x, y in page:
        where.setdefault(k, []).append((x, y))
    pairs = [(i, (x, y), q) for i, (k, x, y) in enumerate(form) for q in where.get(k, [])]
    if len(form) < 6 or len({i for i, _, _ in pairs}) < max(4, 0.3 * len(form)):
        return 0.0, SAME

    def hits(m: Fit) -> list[tuple[int, tuple[float, float], tuple[float, float]]]:
        return [t for t in pairs if abs(m[0] * t[1][0] + m[1] * t[1][1] + m[2] - t[2][0]) < NEAR and abs(m[3] * t[1][0] + m[4] * t[1][1] + m[5] - t[2][1]) < NEAR]

    def score(h: list[Any]) -> float:
        return len({i for i, _, _ in h}) / len(form)

    best, kept, share = SAME, hits(SAME), 0.0
    share = score(kept)
    rnd = random.Random(0)  # the same page always gets the same answer
    for _ in range(300):
        if share > 0.85:
            break
        three = rnd.sample(pairs, 3)
        m = _solve([t[1] for t in three], [t[2] for t in three])
        if m and _sane(m):
            h = hits(m)
            if score(h) > share:
                best, kept, share = m, h, score(h)
    for _ in range(3):
        m = _solve([t[1] for t in kept], [t[2] for t in kept]) if len(kept) >= 4 else None
        if not m or not _sane(m) or score(hits(m)) < share:
            break
        best, kept = m, hits(m)
        share = score(kept)
    return share, best


def straighten(doc: DocumentWords, m: Fit) -> list[list[list[Any]]]:
    """The first page's words at the places they would have on the example, in rows."""
    a, b, c, d, e, f = m
    det = a * e - b * d
    words = []
    for ln in doc.lines:
        if ln.page != doc.lines[0].page:
            break
        for w in ln.words:
            x, y = w.x0 - c, w.mid - f
            x0, y0 = (e * x - b * y) / det, (a * y - d * x) / det
            half, wide = (w.y1 - w.y0) / 2 / e, (w.x1 - w.x0) / a
            words.append(Word(w.text, x0, y0 - half, x0 + wide, y0 + half))
    return [[[w.text, *(round(v, 1) for v in (w.x0, w.y0, w.x1, w.y1))] for w in ln.words] for ln in _group(words)]


def level(doc: DocumentWords) -> Fit:
    """The slope of a page: the turn at which its words fall into the sharpest rows. The example is read level."""
    words = [w for ln in doc.lines if ln.page == doc.lines[0].page for w in ln.words]
    best, slope = -1.0, 0.0
    for step in sorted(range(-16, 17), key=abs):
        s, rows = step * 0.0025, {}
        for w in words:
            for x in (w.x0, w.x1):
                k = round((w.mid - s * x) / 2)
                rows[k] = rows.get(k, 0) + len(w.text)
        sharp = sum((rows.get(k, 0) + 0.5 * rows.get(k + 1, 0)) ** 2 for k in rows)
        if sharp > best * 1.02:
            best, slope = sharp, s
    return (1.0, 0.0, 0.0, slope, 1.0, 0.0)


@dataclass
class Page:
    """One document on its way into a group."""

    id: str
    words: DocumentWords
    masked: set[str] = field(default_factory=set)
    sideways: Fit = SAME


@dataclass
class Form:
    id: str
    first: str  # the document every other one is laid over
    labels: list[Label]
    pages: list[tuple[str, list[Label]]] = field(default_factory=list)  # members, in the example's coordinates

    def settle(self) -> None:
        """Keep the words that most members have. One page alone cannot tell a form's words from what was filled in."""
        few = self.pages[:MEMBERS]
        if len(few) < 2:
            return
        need = max(2, round(0.6 * len(few)))
        kept: list[Label] = []
        for _, words in few[:3]:
            for k, x, y in words:
                if any(k == t and abs(x - a) < NEAR and abs(y - b) < NEAR for t, a, b in kept):
                    continue
                if sum(any(k == t and abs(x - a) < NEAR and abs(y - b) < NEAR for t, a, b in o) for _, o in few) >= need:
                    kept.append((k, x, y))
        if len(kept) >= 6:
            self.labels = kept


@dataclass
class Match:
    state: str  # known | unclear | new | unreadable
    form: str | None
    score: float
    second: float
    fit: Fit = SAME


def match(forms: list[Form], page: Page) -> Match:
    """The form a page is on, or that it is unclear, or that nobody has seen it before."""
    words = features(page.words, page.masked)
    if len(words) < 6:
        return Match("unreadable", None, 0.0, 0.0)
    ranked = sorted(((*align(f.labels, words), f.id) for f in forms), key=lambda t: -t[0])
    if not ranked:
        return Match("new", None, 0.0, 0.0)
    share, fit, name = ranked[0]
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    if share >= SURE:
        return Match("known" if share - second >= LEAD else "unclear", name, share, second, fit)
    return Match("unclear" if share >= 0.35 else "new", name if share >= 0.35 else None, share, second, fit)


def put(forms: list[Form], page: Page) -> Match:
    """Put one more page into its group, opening a new group for a form not seen before."""
    m = match(forms, page)
    if m.state == "known":
        form = next(f for f in forms if f.id == m.form)
        if len(form.pages) < MEMBERS:
            rows = straighten(page.words, m.fit)
            form.pages.append((page.id, [(norm(w[0]), w[1], (w[2] + w[4]) / 2) for r in rows for w in r
                                         if len(norm(w[0])) >= 3 and not re.search(r"\d", w[0]) and norm(w[0]) not in page.masked]))
            form.settle()
    elif m.state == "new":
        words = features(page.words, page.masked)
        form = Form(f"L{len(forms) + 1}", page.id, words, [(page.id, words)])
        forms.append(form)
        return Match("new", form.id, 1.0, m.score)
    return m


def fixed_words(pages: list[list[list[list[Any]]]], filled: set[str]) -> list[Label]:
    """Everything printed on most pages of a group, short words too: what a rule may name as a label.

    The first page is the example, and places are the ones it has. A total below a table moves with the table, so a
    longer word may stand higher or lower. `filled`: words of values, which are not the form's however often they come.
    """
    few = [[(norm(w[0]), w[1], (w[2] + w[4]) / 2) for r in rows for i, w in enumerate(r)
            if norm(w[0]) and (not re.search(r"\d", w[0]) or norm(w[0]) == "3RD") and not (w[0].endswith(")") and i and re.match(r"\(\d", r[i - 1][0]))] for rows in pages[:MEMBERS]]
    need = max(1, round(0.6 * len(few)))
    kept: list[Label] = []
    for k, x, y in few[0]:
        n = sum(any(k == t and abs(x - a) < NEAR and abs(y - b) < NEAR for t, a, b in o) for o in few)
        loose = 0 if len(k) < 4 or k in filled else sum(any(k == t and abs(x - a) < NEAR and abs(y - b) < 160 for t, a, b in o) for o in few)
        if max(n, loose) >= need:
            kept.append((k, x, y))
    return kept
