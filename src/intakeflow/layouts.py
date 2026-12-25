"""Known layouts: recognise a sender's form, and read it with rules learned from earlier documents.

Most business documents come from senders who use the same form every time. After a few
documents of one form have been read (by a model) and released, this module works out
where each value sits: to the right of a label, below it, at a fixed place, or in a
table column. From then on the form can be read by code, at no model cost.

Learning is program search, not training: rules are proposed from one document and kept
only if they give exactly the known values on every document seen so far. What was
learned is a small readable JSON body.

Reading by rules has to be right or decline, so `read` gives up when
- a value that was always there is missing, or two rules for one field disagree,
- a sum or product that held on every earlier document does not hold,
- an identifier has a shape never seen before,
- there is text on the page that neither the rules nor earlier documents explain
  (a new charge, a note, a moved block).
The document then goes to a model like any other.
"""

from __future__ import annotations

import itertools
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .config import DocumentType, FieldDef
from .models import ExtractedDocument, FieldValue, is_empty
from .words import DocumentWords, Line, Word

VERSION = 1
ADDRESS_PARTS = ["name", "attention", "line1", "line2", "city", "state", "postal_code", "country", "phone"]

# ----------------------------------------------------------------- text helpers


def norm(s: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def label_key(s: str) -> str:
    return s.upper().strip(" :;,.")


def shape(s: str) -> str:
    """TJ-3391 -> A-9: the form of an identifier, without its length."""
    return re.sub(r"[A-Za-z]+", "A", re.sub(r"\d+", "9", s.strip()))


NUMBER = re.compile(r"(?<![\w.,])[-(]?\s?(?:[$€£₹]\s?)?-?(\d{1,3}(?:[ ,.'’]\d{2,3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|[.,]\d+)\)?-?(?![\w])")


def to_number(raw: str, comma_decimal: bool = False) -> float | None:
    neg = "-" in raw or (raw.strip().startswith("(") and raw.strip().endswith(")"))
    s = re.sub(r"[^0-9.,]", "", raw)
    s = s.replace(".", "").replace(",", ".") if comma_decimal else s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def numbers(text: str, comma_decimal: bool = False) -> list[float]:
    out = []
    for m in NUMBER.finditer(text.replace("−", "-")):
        v = to_number(m.group(), comma_decimal)
        if v is not None:
            out.append(v)
    return out


DATE_FORMATS = ["%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d", "%m-%d-%Y", "%d-%m-%Y", "%d.%m.%Y", "%m/%d/%y", "%d/%m/%y", "%m-%d-%y", "%d-%m-%y",
                "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y", "%d.%m.%y", "%b-%d-%Y", "%Y%m%d"]
DATE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}[- ][A-Za-z]{3,9}\.?,?[- ]\d{2,4}|[A-Za-z]{3,9}\.?[- ]\d{1,2}(?:st|nd|rd|th)?,?[- ]\d{4}|\b\d{8}\b")


def to_date(text: str, fmt: str) -> str | None:
    m = DATE.search(text)
    if not m:
        return None
    s = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", m.group())
    s = re.sub(r"\s+", " ", s.replace(",", " ").replace(". ", " ")).strip()
    try:
        d = datetime.strptime(s, fmt).date()
    except ValueError:
        return None
    return d.isoformat() if 1990 <= d.year <= 2100 else None


STATE_ZIP = re.compile(r"^(?P<city>[A-Za-zÀ-ÿ .'\-]+?),?\s+(?P<state>[A-Z]{2})\.?,?\s+(?P<postal_code>\d{5}(?:-\d{4})?)(?:,?\s+(?P<country>USA?|United States))?$")
COUNTRY = re.compile(r"^(?:USA?|United States(?: of America)?|Canada|Mexico|India|Germany|France|Brazil)$", re.I)


def parse_address(lines: list[str]) -> dict[str, Any] | None:
    """Name, street and city line of a US-style address block; None when it does not look like one."""
    parts: dict[str, Any] = dict.fromkeys(ADDRESS_PARTS)
    items = [x.strip(" ,") for x in lines if x.strip(" ,")]
    if len(items) == 1:  # all on one line: Acme Corp, 100 Factory Way, Peoria IL 61602
        items = [x.strip() for x in items[0].split(",")]
        if len(items) >= 3 and re.fullmatch(r"[A-Z]{2}\s+\d{5}(-\d{4})?", items[-1]):
            items[-2:] = [f"{items[-2]}, {items[-1]}"]
    if items and COUNTRY.match(items[-1]):
        parts["country"] = items.pop()
    if len(items) < 2:
        return None
    m = STATE_ZIP.match(items[-1])
    if not m:
        return None
    parts.update({k: v for k, v in m.groupdict().items() if v})
    rest = items[:-1]
    street = next((i for i, x in enumerate(rest) if re.match(r"\d+\s|P\.?\s?O\.?\s+Box", x, re.I)), None)
    if street is None or street > 2 or len(rest) - street > 2:
        return None
    if street >= 1:
        parts["name"] = rest[0]
    if street == 2:
        m2 = re.match(r"(?:Attn|Attention|c/o)[:.]?\s*(.+)", rest[1], re.I)
        parts["attention" if m2 else "name"] = m2.group(1) if m2 else f"{rest[0]} {rest[1]}"
    parts["line1"] = rest[street]
    if len(rest) > street + 1:
        parts["line2"] = rest[street + 1]
    return parts


def same_value(kind: str, a: Any, b: Any) -> bool:
    if is_empty(a) or is_empty(b):
        return is_empty(a) and is_empty(b)
    if kind == "address":
        return isinstance(a, dict) and isinstance(b, dict) and all(norm(a.get(p) or "") == norm(b.get(p) or "") for p in ADDRESS_PARTS)
    if kind in ("number", "integer"):
        try:
            return abs(float(a) - float(b)) < 1e-6
        except (TypeError, ValueError):
            return False
    if kind == "boolean":
        return a is b
    return norm(a) == norm(b)


# ----------------------------------------------------------------- transforms: printed text -> value


def _map_key(text: str) -> str:
    return " ".join(re.sub(r"[^A-Z ]", " ", text.upper()).split())


def transforms(f: FieldDef) -> list[list[Any]]:
    if f.type in ("number", "integer"):
        return [["num", k, c] for c in (False, True) for k in (0, 1, 2, -1)]
    if f.type == "date":
        return [["date", x] for x in DATE_FORMATS]
    if f.type in ("enum", "boolean"):
        return [["map", {}]]
    return [["all"], ["strip"], ["first"], ["last"], ["rest"], ["init"], ["paren"], ["noparen"], ["dash0"], ["dash1"], ["colon"]]


def apply(t: list[Any], text: str) -> Any:
    kind = t[0]
    text = text.strip()
    if not text:
        return None
    if kind == "num":
        found = numbers(text, t[2])
        try:
            return found[t[1]]
        except IndexError:
            return None
    if kind == "date":
        return to_date(text, t[1])
    if kind == "map":
        return t[1].get(_map_key(text))
    words = text.split()
    if kind == "all":
        out = text
    elif kind == "strip":
        out = text.strip(" ()[]:;,.#*")
    elif kind == "first":
        out = words[0]
    elif kind == "last":
        out = words[-1]
    elif kind == "rest":
        out = " ".join(words[1:])
    elif kind == "init":
        out = " ".join(words[:-1])
    elif kind == "paren":
        m = re.search(r"\(([^()]+)\)", text)
        out = m.group(1) if m else ""
    elif kind == "noparen":
        out = " ".join(re.sub(r"\([^()]*\)", " ", text).split())
    elif kind in ("dash0", "dash1"):
        bits = re.split(r"\s+[-–—|]\s+", text, maxsplit=1)
        out = bits[int(kind[-1])] if len(bits) == 2 else ""
    elif kind == "colon":
        out = text.split(":", 1)[1].strip() if ":" in text else ""
    elif kind == "prefix":
        out = text[len(t[1]):].strip() if text.upper().startswith(t[1].upper()) else ""
    else:
        raise ValueError(kind)
    return out or None


def fit(f: FieldDef, pairs: list[tuple[str, Any]]) -> list[Any] | None:
    """The first transform that turns every text into its value."""
    if f.type in ("enum", "boolean"):
        table: dict[str, Any] = {}
        for text, v in pairs:
            k = _map_key(text)
            if is_empty(v) and not k:
                continue
            if not k or is_empty(v) or table.get(k, v) != v:
                return None
            table[k] = v
        return ["map", table] if table else None
    options = transforms(f)
    if f.type == "string":
        text, v = next(((t, v) for t, v in pairs if not is_empty(v) and t), ("", ""))
        at = text.upper().find(str(v).upper())
        if at > 0 and text.upper().endswith(str(v).upper()):
            options = [*options, ["prefix", text[:at]]]
    for t in options:
        if all(same_value(f.type, apply(t, text), v) for text, v in pairs):
            return t
    return None


# ----------------------------------------------------------------- places: where on the page

Span = tuple[int, int, int]  # line, first word, end


def _find_label(line: Line, label: list[str]) -> list[int]:
    keys = [label_key(w.text) for w in line.words]
    n = len(label)
    return [i for i in range(len(keys) - n + 1) if keys[i:i + n] == label]


def _segment(line: Line, i: int) -> tuple[int, int]:
    return next((s for s in line.segments if s[0] <= i < s[1]), (i, i + 1))


def _take(line: Line, i: int, how: Any) -> tuple[int, int]:
    a, b = _segment(line, i)
    if how == "segment":
        return i, b
    if how == "line":
        return i, len(line.words)
    if isinstance(how, int):
        return i, min(i + how, len(line.words))
    stop = next((j for j in range(i + 1, len(line.words)) if label_key(line.words[j].text) == how), None)
    return (i, stop) if stop else (i, i)


def _under(doc: DocumentWords, li: int, x0: float, x1: float, nth: int = 1, loose: float = 3) -> Span | None:
    """The nth segment below a line that overlaps a horizontal range."""
    here = doc.lines[li]
    last = here.words[0].y1
    for j in range(li + 1, len(doc.lines)):
        ln = doc.lines[j]
        if ln.page != here.page or ln.y - last > 40:
            return None
        for a, b in ln.segments:
            if ln.words[a].x0 < x1 + loose and ln.words[b - 1].x1 > x0 - loose:
                last = ln.words[a].y1
                nth -= 1
                if nth == 0:
                    return j, a, b
                break
    return None


def locate(place: dict[str, Any], doc: DocumentWords) -> list[Span]:
    """Every spot a place points at, in reading order."""
    out: list[Span] = []
    if place["kind"] == "at":
        for li, ln in enumerate(doc.lines):
            if ln.page != place["page"]:
                continue
            for a, _ in ln.segments:
                if abs(ln.words[a].x0 - place["x"]) < 4 and abs(ln.words[a].y0 - place["y"]) < 4:
                    out.append((li, *_take(ln, a, place["take"])))
        return out
    for li, ln in enumerate(doc.lines):
        for i in _find_label(ln, place["label"]):
            end = i + len(place["label"])
            if place["kind"] == "right":
                if end < len(ln.words):
                    out.append((li, *_take(ln, end, place["take"])))
            else:
                hit = _under(doc, li, ln.words[i].x0, ln.words[end - 1].x1, place["nth"])
                if hit:
                    out.append((hit[0], *_take(doc.lines[hit[0]], hit[1], place["take"])))
    return [s for s in out if s[2] > s[1]]


def _block(doc: DocumentWords, start: Span, most: int) -> list[Span]:
    """An address block: segments under each other, left-aligned with the first."""
    li, a, b = start
    ln = doc.lines[li]
    x, y, h = ln.words[a].x0, ln.words[a].y0, max(ln.words[a].y1 - ln.words[a].y0, 6)
    out = [start]
    for j in range(li + 1, len(doc.lines)):
        if len(out) >= most:
            break
        nxt = doc.lines[j]
        if nxt.page != ln.page or nxt.y - y > 2.1 * h:
            break
        seg = next((s for s in nxt.segments if abs(nxt.words[s[0]].x0 - x) < 4), None)
        if seg:
            out.append((j, *seg))
            y = nxt.words[seg[0]].y0
    return out


def _text(doc: DocumentWords, s: Span) -> str:
    return doc.lines[s[0]].text(s[1], s[2])


def _places_for(doc: DocumentWords, s: Span) -> list[dict[str, Any]]:
    """Ways to describe where a span sits."""
    li, a, b = s
    ln = doc.lines[li]
    seg = _segment(ln, a)
    takes: list[Any] = ["segment"] if b == seg[1] else []
    if b < len(ln.words) and not re.search(r"\d", ln.words[b].text) and label_key(ln.words[b].text):
        takes.append(label_key(ln.words[b].text))
    takes.append(b - a)
    out: list[dict[str, Any]] = []
    prev = next((q for q in ln.segments if q[1] == a), None)  # "Terms:      Net 30": the label is the segment before
    sizes = [n for n in (2, 3, 1, 4) if a - n >= seg[0]] + ([prev[1] - prev[0]] if prev and prev[1] - prev[0] <= 4 else [])
    for n in sizes:
        label = [label_key(w.text) for w in ln.words[a - n:a]]
        if len(label) == n and any(re.search(r"[A-Z#]", x) for x in label) and not any(re.search(r"\d", x) for x in label):
            out += [{"kind": "right", "label": label, "take": t} for t in takes]
    if not out and b == seg[1]:  # "Sales tax 6.25% 601.52": a rate stands between the label and the amount
        k = a
        while k > seg[0] and re.search(r"\d", ln.words[k - 1].text):
            k -= 1
        label = [label_key(w.text) for w in ln.words[seg[0]:k]]
        if k < a and 1 <= len(label) <= 4 and any(label) and not any(re.search(r"\d", x) for x in label):
            out.append({"kind": "right", "label": label, "take": "segment"})
    if a == seg[0]:
        above, nth = [], 0
        x0, x1 = ln.words[a].x0, ln.words[b - 1].x1
        for j in range(li - 1, max(-1, li - 12), -1):
            up = doc.lines[j]
            if up.page != ln.page:
                break
            hit = next(((p, q) for p, q in up.segments if up.words[p].x0 < x1 + 3 and up.words[q - 1].x1 > x0 - 3), None)
            if hit:
                nth += 1
                words = [label_key(w.text) for w in up.words[hit[0]:hit[1]]]
                if len(words) <= 5 and not any(re.search(r"\d", w) for w in words) and any(words):
                    above.append((words, nth))
                if nth >= 3:
                    break
        out += [{"kind": "below", "label": w, "nth": n, "take": t} for w, n in above for t in takes]
        out += [{"kind": "at", "page": ln.page, "x": round(ln.words[a].x0, 1), "y": round(ln.words[a].y0, 1), "take": t} for t in takes]
    return out


def _spans_of(doc: DocumentWords, f: FieldDef, value: Any, evidence: str | None) -> list[Span]:
    """Where a known value is printed."""
    out: list[Span] = []
    if f.type == "address":
        firsts = [norm(value.get(p) or "") for p in ("name", "line1")]
        for li, ln in enumerate(doc.lines):
            for a, b in ln.segments:
                n = [norm(w.text) for w in ln.words[a:b]]
                for i in range(len(n)):
                    joined = "".join(n[i:])
                    if any(x and joined.startswith(x) for x in firsts[:1] or firsts):
                        out.append((li, a + i, b))
                        break
        if not out and firsts[1]:
            for li, ln in enumerate(doc.lines):
                out += [(li, a, b) for a, b in ln.segments if norm(ln.text(a, b)).startswith(firsts[1])]
        return out
    want = norm(value) if f.type == "string" else norm(evidence or "") if f.type in ("enum", "boolean") else ""
    for li, ln in enumerate(doc.lines):
        for a in range(len(ln.words)):
            if f.type in ("number", "integer"):
                t = ln.words[a].text
                if any(abs(v - float(value)) < 1e-6 for c in (False, True) for v in numbers(t, c)):
                    out.append((li, a, a + 1))
            elif f.type == "date":
                year = str(value)[2:4]  # a date is printed with its year: skip words that cannot hold one
                for n in (1, 2, 3):
                    if a + n <= len(ln.words) and year in ln.words[a + n - 1].text and DATE.match(ln.text(a, a + n).lstrip("(")) and any(to_date(ln.text(a, a + n), x) == value for x in DATE_FORMATS):
                        out.append((li, a, a + n))
                        break
            elif want:
                got = ""
                for b in range(a, min(a + 14, len(ln.words))):
                    got += norm(ln.words[b].text)
                    if got == want or (b == a and len(want) >= 4 and got.endswith(want)):
                        out.append((li, a, b + 1))
                        break
                    if not want.startswith(got):
                        break
    return out


def _wrapped(doc: DocumentWords, f: FieldDef, value: Any) -> list[Span]:
    """Where a value is printed; for a text that wraps, where its first printed line is."""
    out = _spans_of(doc, f, value, None)
    words = str(value).split()
    while not out and f.type == "string" and len(words) > 1:
        words.pop()
        out = _spans_of(doc, f, " ".join(words), None)
    return out


def row_spans(dt: DocumentType, doc: DocumentWords, known: ExtractedDocument) -> list[tuple[int, dict[str, Span]]]:
    """Where the line items of a read document are printed: for each, the line it starts on and the spot of every value.

    Works on nested tables too. Rows come in reading order, and a row starts on the first line, after the row before,
    that holds most of its values. Rows that cannot be placed are left out.
    """
    out: list[tuple[int, dict[str, Span]]] = []
    cache: dict[tuple[str, str], list[Span]] = {}

    def spans(f: FieldDef, v: Any) -> list[Span]:
        key = (f.type, str(v))
        if key not in cache:
            cache[key] = _wrapped(doc, f, v)
        return cache[key]

    after = -1
    for row in known.lines:
        spots: dict[str, list[Span]] = {}
        for f in dt.line_item_fields:
            v = row.get(f.name)
            if v and not is_empty(v.value) and f.type not in ("enum", "boolean", "address"):
                spots[f.name] = [s for s in spans(f, v.value) if s[0] > after]
        best, anchor = 0.0, None
        for li in sorted({s[0] for ss in spots.values() for s in ss})[:80]:
            score = sum(1.0 if any(s[0] == li for s in ss) else 0.6 if any(li < s[0] <= li + 4 for s in ss) else 0.0 for ss in spots.values())
            if score > best + 0.01:
                best, anchor = score, li
            if best >= len(spots) - 0.5:
                break
        if anchor is None or best < 0.5 * len(spots):
            continue
        taken: dict[str, Span] = {}
        for name, ss in spots.items():
            hit = next((s for s in ss if anchor <= s[0] <= anchor + 5 and s not in taken.values()), None)
            if hit:
                taken[name] = hit
        out.append((anchor, taken))
        after = anchor
    return out


def _example(dt: DocumentType, samples: list[Sample]) -> dict[str, Any] | None:
    """Two printed line items of an earlier document and how they were read: the shortest way to explain a nested table."""
    for s in samples:
        if len(s.document.lines) < 2 or s.words.source == "none":
            continue
        rows = row_spans(dt, s.words, s.document)
        if len(rows) != len(s.document.lines) or s.words.lines[rows[0][0]].page != s.words.lines[rows[1][0]].page:
            continue
        end = rows[2][0] if len(rows) > 2 else rows[1][0] + 4
        lines = [ln for ln in s.words.lines[max(0, rows[0][0] - 2):min(end, rows[0][0] + 24)] if ln.page == s.words.lines[rows[0][0]].page]
        return {"printed": "\n".join(ln.text() for ln in lines), "read": [{n: v.value for n, v in row.items()} for row in s.document.lines[:2]]}
    return None


# ----------------------------------------------------------------- samples and layouts


@dataclass
class Sample:
    """A document whose values are known: read by a model and released, or corrected by a person."""

    words: DocumentWords
    document: ExtractedDocument
    key: str = ""
    at: str = ""

    def dump(self) -> dict[str, Any]:
        return {"key": self.key, "at": self.at, "source": self.words.source, "pages": self.words.pages,
                "lines": [[ln.segments, [[w.text, round(w.x0, 1), round(w.y0, 1), round(w.x1, 1), round(w.y1, 1), w.page] for w in ln.words]]
                          for ln in self.words.lines],
                "document": self.document.model_dump(mode="json", include={"document_type", "header", "lines"})}

    @classmethod
    def load(cls, d: dict[str, Any]) -> Sample:
        lines = [Line([Word(*w) for w in ws], [tuple(s) for s in segs]) for segs, ws in d["lines"]]
        return cls(DocumentWords(lines, d["source"], d["pages"]), ExtractedDocument.model_validate(d["document"]), d["key"], d["at"])


class Declined(Exception):
    """The rules do not fit this document. The message says why."""


@dataclass
class Reading:
    document: ExtractedDocument
    spans: list[Span] = field(default_factory=list)


def _features(doc: DocumentWords) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for ln in doc.lines:
        for w in ln.words:
            k = label_key(w.text)
            if len(k) >= 2 and not re.search(r"\d", k):
                out.setdefault(k, []).append(w.x0)
    return out


def static_words(samples: list[Sample]) -> dict[str, float]:
    """Words that appear at the same horizontal place on (nearly) every sample, with that place."""
    feats = [_features(s.words) for s in samples]
    out: dict[str, float] = {}
    for k, xs in feats[0].items():
        for x in xs:
            if sum(any(abs(x - y) < 12 for y in f.get(k, [])) for f in feats) >= max(1, len(feats) - len(feats) // 4):
                out[f"{k}|{round(x)}"] = x
    return out


def similarity(static: dict[str, float], doc: DocumentWords) -> float:
    if len(static) < 4:
        return 0.0
    feats = _features(doc)
    return sum(any(abs(x - y) < 14 for y in feats.get(k.rsplit("|", 1)[0], [])) for k, x in static.items()) / len(static)


def bar(samples: int) -> float:
    """How alike a document must be. One sample's fixed words are not separable from its values yet, so the bar is lower."""
    return {1: 0.55, 2: 0.65}.get(samples, 0.8)


# ----------------------------------------------------------------- learning


def learn(dt: DocumentType, samples: list[Sample]) -> dict[str, Any]:
    """Rules that reproduce every sample. `open` lists fields no rule was found for."""
    body: dict[str, Any] = {"version": VERSION, "header": {}, "open": [], "table": None, "checks": []}
    used: list[set[tuple[int, int]]] = [set() for _ in samples]
    for f in dt.header_fields:
        values = [s.document.header.get(f.name) or FieldValue() for s in samples]
        if all(is_empty(v.value) for v in values):
            continue
        found = _learn_header(f, samples, values)
        if not found:
            body["open"].append(f"header.{f.name}")
            continue
        rule = {"rules": found, "nullable": any(is_empty(v.value) for v in values)}
        if f.type == "string" and all(re.search(r"\d", str(v.value)) for v in values if not is_empty(v.value)):
            rule["shapes"] = sorted({shape(str(v.value)) for v in values if not is_empty(v.value)})
        body["header"][f.name] = rule
        for i, s in enumerate(samples):
            _, spans = _run_header(f, rule, s.words)
            used[i] |= {(li, k) for li, a, b in spans for k in range(a, b)}
    body["example"] = _example(dt, samples)
    if any(s.document.lines for s in samples):
        try:
            body["table"] = _learn_table(dt, samples, used, body["open"])
        except Declined as e:
            body["open"].append(f"lines ({e})")
    body["checks"] = _learn_checks(dt, samples)
    body["known"] = _known_text(samples, used, body["table"])
    return body


def _learn_header(f: FieldDef, samples: list[Sample], values: list[FieldValue]) -> list[dict[str, Any]]:
    first = next(i for i, v in enumerate(values) if not is_empty(v.value))
    kinds: dict[str, dict[str, Any]] = {}
    tried: set[str] = set()
    seeds = [i for i, v in enumerate(values) if not is_empty(v.value)][:2]
    for i in seeds or [first]:
        for span in _spans_of(samples[i].words, f, values[i].value, values[i].evidence)[:12]:
            for place in _places_for(samples[i].words, span):
                sig = repr(place)
                kind = place["kind"]
                if sig in tried or kind in kinds:
                    continue
                tried.add(sig)
                rule = _fit_place(f, place, samples, values)
                if rule:
                    kinds[kind] = rule
    found = [kinds[k] for k in ("right", "below", "at") if k in kinds]
    if len(found) > 1 and "at" in kinds and len(samples) < 3:
        found = [r for r in found if r["place"]["kind"] != "at"]
    if not found and len(samples) >= 3 and f.type != "address":
        v0 = values[0].value
        ev = values[0].evidence or (str(v0) if f.type == "string" else "")
        if all(same_value(f.type, v.value, v0) for v in values) and ev and all(norm(ev) in norm(s.words.text) for s in samples):
            found = [{"place": {"kind": "same", "text": norm(ev)}, "value": v0}]
    return found


def _candidates_text(f: FieldDef, place: dict[str, Any], doc: DocumentWords) -> list[tuple[str, list[Span]]]:
    out = []
    for s in locate(place, doc):
        spans = _block(doc, s, place.get("lines", 5)) if f.type == "address" else [s]
        out.append(("\n".join(_text(doc, x) for x in spans), spans))
    return out


def _fit_place(f: FieldDef, place: dict[str, Any], samples: list[Sample], values: list[FieldValue]) -> dict[str, Any] | None:
    if f.type == "address":
        for lines in (5, 4, 3, 2, 1):
            p = {**place, "take": "segment", "lines": lines}
            memory: dict[str, Any] = {}
            parsed = True
            for s, v in zip(samples, values):
                c = _candidates_text(f, p, s.words)
                if is_empty(v.value):
                    if c:
                        break
                    continue
                if not c:
                    break
                text = c[0][0]
                parts = [norm(x) for k, x in v.value.items() if x and k != "country"]
                if not all(x in norm(text) for x in parts) or norm(memory.get(norm(text), v.value)) != norm(v.value):
                    break
                memory[norm(text)] = v.value
                parsed = parsed and same_value("address", parse_address(text.split("\n")), v.value)
            else:
                if memory:
                    return {"place": p, "parse": parsed, "memory": memory}
        return None
    pairs, missing = [], False
    for s, v in zip(samples, values):
        c = _candidates_text(f, place, s.words)
        if is_empty(v.value):
            if c:
                pairs.append((c[0][0], None))
            continue
        if not c:
            missing = True
            break
        pairs.append((c[0][0], v.value))
    if missing:
        return None
    if any(v is None and f.type in ("enum", "boolean") for _, v in pairs):
        return None
    t = fit(f, pairs)
    return {"place": place, "how": t} if t else None


def _run_header(f: FieldDef, rule: dict[str, Any], doc: DocumentWords) -> tuple[Any, list[Span]]:
    values: list[Any] = []
    spans: list[Span] = []
    for r in rule["rules"]:
        place = r["place"]
        if place["kind"] == "same":
            if place["text"] in norm(doc.text):
                hit = next((s for s in _spans_of(doc, FieldDef(name="x"), place["text"], None)), None)
                return r["value"], [hit] if hit else []
            return None, []
        c = _candidates_text(f, place, doc)
        if not c:
            continue
        text, at = c[0]
        if f.type == "address":
            v = r["memory"].get(norm(text))
            if v is None and r["parse"]:
                v = parse_address(text.split("\n"))
            if v is None:
                raise Declined(f"{f.name}: address not in a known form")
        else:
            v = apply(r["how"], text)
            if v is None and f.type in ("enum", "boolean"):
                raise Declined(f"{f.name}: unknown wording {text[:40]!r}")
        if is_empty(v):
            continue
        values.append(v)
        spans += at
    if any(not same_value(f.type, values[0], v) for v in values[1:]):
        raise Declined(f"{f.name}: two rules disagree")
    return (values[0] if values else None), spans


# ----------------------------------------------------------------- tables


TURN = re.compile(r"\bcontinue[ds]?\b|\bpage\s+\d+", re.I)  # "Continued on page 2"


def _header_line(doc: DocumentWords, text: str, after: int = 0) -> int | None:
    return next((i for i in range(after, len(doc.lines)) if label_key(doc.lines[i].text()) == text), None)


def _lead(line: Line) -> str:
    """The fixed words a line starts with: 'Subtotal' of 'Subtotal 6,187.50'."""
    out = []
    for w in line.words[:3]:
        if re.search(r"\d", w.text) or not re.search(r"[A-Za-z]", w.text):
            break
        out.append(label_key(w.text))
    return " ".join(out)


def _cells(line: Line, bounds: list[float]) -> dict[int, list[Word]]:
    out: dict[int, list[Word]] = {}
    for w in line.words:
        c = sum((w.x0 + w.x1) / 2 >= b for b in bounds)
        out.setdefault(c, []).append(w)
    return out


def _learn_table(dt: DocumentType, samples: list[Sample], used: list[set[tuple[int, int]]], open_: list[str]) -> dict[str, Any]:
    fields = dt.line_item_fields
    grids: list[tuple[int, list[tuple[int, list[int]]], int]] = []  # header line, rows (line, continuation lines), end line
    head_text = None
    for s in samples:
        doc = s.words
        rows: list[int] = []
        spans = [{f.name: {sp[0] for sp in _spans_of(doc, f, row[f.name].value, row[f.name].evidence)}
                  for f in fields if f.name in row and not is_empty(row[f.name].value)} for row in s.document.lines]
        for per in spans:
            score = Counter(li for lines in per.values() for li in lines if li > (rows[-1] if rows else -1))
            if not score:
                raise Declined("a line was not found on the page")
            top = max(score.values())
            rows.append(min(li for li, n in score.items() if n == top))
        if not rows:
            continue
        if head_text is None:
            for li in range(rows[0] - 1, max(-1, rows[0] - 6), -1):
                ln = doc.lines[li]
                if len(ln.segments) >= 2 and not re.search(r"\d{2,}", ln.text()):
                    t = label_key(ln.text())
                    if all(_header_line(o.words, t) is not None for o in samples if o.document.lines):
                        head_text = t
                        break
        if head_text is None:
            raise Declined("no fixed column headings")
        head = max(i for i in range(rows[0]) if label_key(doc.lines[i].text()) == head_text) if any(
            label_key(doc.lines[i].text()) == head_text for i in range(rows[0])) else None
        if head is None:
            raise Declined("column headings are not above the lines")
        full: list[tuple[int, list[int]]] = []
        for i, li in enumerate(rows):
            stop = rows[i + 1] if i + 1 < len(rows) else len(doc.lines)
            texts = [norm(v.value) for v in s.document.lines[i].values() if isinstance(v.value, str)]
            more = []
            for j in range(li + 1, stop):
                t = norm(doc.lines[j].text())
                if doc.lines[j].page == doc.lines[li].page and t and any(t in x for x in texts):
                    more.append(j)
                else:
                    break
            if i + 1 < len(rows) and not more and stop - li - 1 <= 3:
                # Wrapped text of a column that is no field of this type: whatever stands between two rows is part of the first.
                between = range(li + 1, stop)
                if all(doc.lines[j].page == doc.lines[li].page and label_key(doc.lines[j].text()) != head_text for j in between):
                    more = list(between)
            full.append((li, more))
        grids.append((head, full, 0))
    # Columns: horizontal ranges no word of the headings or of any row crosses.
    marks: list[tuple[float, float]] = []
    heads: list[tuple[float, float]] = []
    active = [s for s in samples if s.document.lines]
    for s, (head, full, _) in zip(active, grids):
        hl = s.words.lines[head]
        heads += [(hl.words[a].x0, hl.words[b - 1].x1) for a, b in hl.segments]
        for li in [head] + [x for r, more in full for x in (r, *more)]:
            ln = s.words.lines[li]
            marks += [(ln.words[a].x0, ln.words[b - 1].x1) for a, b in ln.segments]
    cols: list[list[float]] = []
    for x0, x1 in sorted(marks):
        if cols and x0 < cols[-1][1] + 2:
            cols[-1][1] = max(cols[-1][1], x1)
        else:
            cols.append([x0, x1])
    merged: list[list[float]] = []
    for c in cols:
        if merged and not any(h0 < c[1] and h1 > c[0] for h0, h1 in heads):
            merged[-1][1] = c[1]
        else:
            merged.append(c)
    bounds = [round((a[1] + b[0]) / 2, 1) for a, b in zip(merged, merged[1:])]

    # A continuation of the last row: nothing marks its end but where it stands, and that other documents do not have it.
    wrapped = {c for s, (_, full, _) in zip(active, grids) for _, more in full for x in more for c in _cells(s.words.lines[x], bounds)}
    everywhere = Counter(t for s in active for t in {_lead(ln) for ln in s.words.lines})
    for g, (s, (head, full, _)) in enumerate(zip(active, grids)):
        li, more = full[-1]
        j = (more[-1] if more else li) + 1
        while j < len(s.words.lines) and not more and s.words.lines[j].page == s.words.lines[li].page and len(more) < 3:
            ln = s.words.lines[j]
            if not set(_cells(ln, bounds)) <= wrapped or everywhere[_lead(ln)] == len(active) or ln.words[0].y0 - s.words.lines[j - 1].words[0].y1 > 6:
                break
            more.append(j)
            j += 1
        grids[g] = (head, full, j)

    table_rows: list[tuple[dict[int, list[str]], dict[str, Any]]] = []
    keys: set[int] | None = None
    wraps: set[int] = set()
    ends: set[str] = set()
    for k, (s, (_, full, end)) in enumerate(zip(active, grids)):
        i = samples.index(s)
        for (li, more), row in zip(full, s.document.lines):
            first = _cells(s.words.lines[li], bounds)
            keys = set(first) if keys is None else keys & set(first)
            cell = {c: [" ".join(w.text for w in ws)] for c, ws in first.items()}
            for m in more:
                extra = _cells(s.words.lines[m], bounds)
                wraps |= set(extra)
                for c, ws in extra.items():
                    cell.setdefault(c, [""]).append(" ".join(w.text for w in ws))
            table_rows.append((cell, {n: v.value for n, v in row.items()}))
            used[i] |= {(x, w) for x in (li, *more) for w in range(len(s.words.lines[x].words))}
        nxt = s.words.lines[end] if end < len(s.words.lines) else None
        if nxt is not None:
            lead = _lead(nxt)
            if not lead:
                raise Declined("no fixed text after the lines")
            ends.add(lead)
        del k
    if not keys:
        raise Declined("no column is always filled")
    under = [[label_key(s.words.lines[x].text()) for x in range(head + 1, full[0][0])] for s, (head, full, _) in zip(active, grids)]
    if len(under[0]) > 2 or any(u != under[0] for u in under):
        raise Declined("changing text between the column headings and the lines")
    out: dict[str, Any] = {"head": head_text, "under": under[0], "bounds": bounds, "keys": sorted(keys), "wraps": sorted(wraps), "ends": sorted(ends), "fields": {}}
    for f in fields:
        pairs_v = [r.get(f.name) for _, r in table_rows]
        if all(is_empty(v) for v in pairs_v):
            continue
        for c, part in itertools.product(range(len(bounds) + 1), ("all", "first", "more")):
            texts = [_part(cell.get(c, []), part) for cell, _ in table_rows]
            t = fit(f, list(zip(texts, pairs_v)))
            if t:
                rule: dict[str, Any] = {"column": c, "part": part, "how": t, "nullable": any(is_empty(v) for v in pairs_v)}
                out["fields"][f.name] = rule
                break
        else:
            open_.append(f"lines.{f.name}")
    return out


def _part(cell: list[str], part: str) -> str:
    if part == "all":
        return " ".join(x for x in cell if x)
    return (cell[0] if cell else "") if part == "first" else " ".join(cell[1:])


def _read_table(dt: DocumentType, table: dict[str, Any], doc: DocumentWords) -> tuple[list[dict[str, FieldValue]], set[int]]:
    li = _header_line(doc, table["head"])
    if li is None:
        raise Declined("the column headings are not there")
    taken, taken_heading = {li}, False
    rows: list[tuple[int, dict[int, list[str]]]] = []
    li += 1
    while li < len(doc.lines):
        ln = doc.lines[li]
        lead = _lead(ln)
        if taken_heading or label_key(doc.lines[li - 1].text()) == table["head"]:
            taken_heading = label_key(ln.text()) in table["under"]
            if taken_heading:
                taken.add(li)
                li += 1
                continue
        if label_key(ln.text()) == table["head"]:
            taken.add(li)
            li += 1
            continue
        cells = _cells(ln, table["bounds"])
        is_end = any(lead == e or lead.startswith(e + " ") for e in table["ends"])
        if not is_end and set(table["keys"]) <= set(cells):
            rows.append((li, {c: [" ".join(w.text for w in ws)] for c, ws in cells.items()}))
            taken.add(li)
        elif not is_end and rows and set(cells) <= set(table["wraps"]) and ln.page == doc.lines[rows[-1][0]].page:
            for c, ws in cells.items():
                rows[-1][1].setdefault(c, [""]).append(" ".join(w.text for w in ws))
            taken.add(li)
        else:
            again = _header_line(doc, table["head"], li)  # the table goes on under repeated headings
            if again is not None:
                taken |= {x for x in range(li, again) if TURN.search(doc.lines[x].text())}
            if again is None:
                if not is_end:
                    raise Declined(f"unexpected text in the lines: {ln.text()[:50]!r}")
                break
            li = again
            taken.add(li)
        li += 1
    else:
        if table["ends"]:
            raise Declined("the end of the lines was not found")
    if not rows:
        raise Declined("no lines found")
    out = []
    for li, cells in rows:
        row: dict[str, FieldValue] = {}
        for f in dt.line_item_fields:
            rule = table["fields"].get(f.name)
            if rule is None:
                row[f.name] = FieldValue(value=None, confidence=0.99)
                continue
            text = _part(cells.get(rule["column"], []), rule["part"])
            v = apply(rule["how"], text)
            if v is None and (not rule["nullable"] or (text and rule["how"][0] in ("map", "num", "date"))):
                raise Declined(f"line {len(out) + 1}: cannot read {f.name} from {text[:40]!r}")
            if v is not None and f.type == "integer":
                v = int(v)
            row[f.name] = FieldValue(value=v, confidence=0.99 if v is not None else 0.95, page=doc.lines[li].page + 1, evidence=text or None)
        out.append(row)
    return out, taken


# ----------------------------------------------------------------- sums that always hold


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 0.011 + abs(b) * 1e-6


def _figures(dt: DocumentType, d: ExtractedDocument) -> tuple[dict[str, float], list[dict[str, float]]]:
    num = lambda fs, row: {f.name: float(row[f.name].value) for f in fs  # noqa: E731
                           if f.type in ("number", "integer") and f.name in row and not is_empty(row[f.name].value)}
    return num(dt.header_fields, d.header), [num(dt.line_item_fields, ln) for ln in d.lines]


def _learn_checks(dt: DocumentType, samples: list[Sample]) -> list[list[Any]]:
    figs = [_figures(dt, s.document) for s in samples]
    checks: list[list[Any]] = []
    known: set[frozenset[str]] = set()  # the same relation written another way adds nothing
    lf = [f.name for f in dt.line_item_fields if f.type in ("number", "integer")]
    hf = [f.name for f in dt.header_fields if f.type in ("number", "integer")]
    rows = [r for _, ls in figs for r in ls]
    for a, b, c in itertools.permutations(lf, 3):
        if a > b:
            continue
        have = [r for r in rows if a in r and b in r and c in r]
        if len(have) >= 3 and len(have) == len(rows) and all(_close(r[a] * r[b], r[c]) for r in have) and any(r[a] != 1 and r[b] != 1 for r in have):
            checks.append(["product", a, b, c])
    present = [h for h in hf if all(h in head for head, _ in figs)]
    if len(samples) >= 2:
        for f in lf:
            if all(ls and all(f in r for r in ls) for _, ls in figs):
                for total in present:
                    others = [h for h in hf if h != total]
                    hit = _sum_with(figs, lambda i, f=f: sum(r[f] for r in figs[i][1]), total, others)
                    terms = frozenset(["line." + f, total, *(h for h, _ in hit or [])])
                    if hit is not None and terms not in known and figs_vary(figs, total):
                        known.add(terms)
                        checks.append(["sum", f, total, hit])
        for total, base in itertools.permutations(present, 2):
            hit = _sum_with(figs, lambda i, base=base: figs[i][0][base], total, [h for h in hf if h not in (total, base)])
            terms = frozenset([base, total, *(h for h, _ in hit or [])])
            if hit and terms not in known and figs_vary(figs, total) and figs_vary(figs, base):
                known.add(terms)
                checks.append(["add", base, total, hit])
    # An amount that was zero on every sample may belong in a sum: nobody can tell yet.
    silent = [h for h in hf if not any(head.get(h) for head, _ in figs)]
    return [[*c, silent] if c[0] != "product" else [*c, []] for c in checks]


def figs_vary(figs: list, name: str) -> bool:
    return len({head.get(name) for head, _ in figs}) > 1


def _sum_with(figs: list, base: Any, total: str, others: list[str]) -> list[list[Any]] | None:
    """Header amounts (with a sign) that bring `base` to `total` on every sample; [] if none are needed."""
    gap = [figs[i][0][total] - base(i) for i in range(len(figs))]
    if all(abs(g) <= 0.011 for g in gap):
        return []
    useful = [h for h in others if any(head.get(h) for head, _ in figs)][:6]
    for n in (1, 2, 3, 4):
        for combo in itertools.combinations(useful, n):
            for signs in itertools.product((1, -1), repeat=n):
                if all(abs(g - sum(s * figs[i][0].get(h, 0.0) for h, s in zip(combo, signs))) <= 0.011 for i, g in enumerate(gap)):
                    return [[h, s] for h, s in zip(combo, signs)]
    return None


def failed_checks(dt: DocumentType, checks: list[list[Any]], d: ExtractedDocument) -> list[str]:
    head, lines = _figures(dt, d)
    out = []
    for kind, a, b, c, silent in checks:
        if kind == "product":
            for i, r in enumerate(lines):
                if not (a in r and b in r and c in r and _close(r[a] * r[b], r[c])):
                    out.append(f"line {i + 1}: {a} x {b} is not {c}")
        else:
            base = sum(r.get(a, 0.0) for r in lines) if kind == "sum" else head.get(a)
            total = head.get(b)
            if base is None or total is None:
                out.append(f"{a} or {b} is missing")
                continue
            gap = total - base - sum(s * head.get(h, 0.0) for h, s in c)
            new = [head[h] for h in silent if head.get(h)]
            if abs(gap) > 0.011 and not any(abs(gap - sum(x)) <= 0.011 for x in itertools.product(*[(0, v, -v) for v in new])):
                out.append(f"{a} does not add up to {b}")
    return out


# ----------------------------------------------------------------- text nobody expected


def _leftover(doc: DocumentWords, used: set[tuple[int, int]]) -> list[tuple[int, int, int]]:
    out = []
    for li, ln in enumerate(doc.lines):
        for a, b in ln.segments:
            free = [k for k in range(a, b) if (li, k) not in used]
            if free:
                out.append((li, free[0], free[-1] + 1))
    return out


def _known_text(samples: list[Sample], used: list[set[tuple[int, int]]], table: dict[str, Any] | None) -> dict[str, Any]:
    """Words every sample has, and the places where the text changes without being a field (a buyer's name, a page number)."""
    seen: Counter[str] = Counter()
    for s, u in zip(samples, used):
        seen.update({label_key(s.words.lines[li].words[k].text) for li, a, b in _leftover(s.words, u) for k in range(a, b)})
    words = {w for w, n in seen.items() if n >= max(2, len(samples) - len(samples) // 4)}
    free: list[dict[str, Any]] = []
    for s, u in zip(samples, used):
        for li, a, b in _leftover(s.words, u):
            ln = s.words.lines[li]
            if all(label_key(ln.words[k].text) in words for k in range(a, b)):
                continue
            lead = []
            for k in range(_segment(ln, a)[0], b):
                w = label_key(ln.words[k].text)
                if w not in words or re.search(r"\d", w):
                    break
                lead.append(w)
            spot = {"lead": lead, "x": round(ln.words[a].x0), "y": None if lead else round(ln.words[a].y0), "page": ln.page}
            if spot not in free:
                free.append(spot)
    # A place counts as free only if it held changing text on most samples; one stray note does not make a place for notes.
    keep = [f for f in free if sum(any(_fits(f, s.words.lines[li], a, b) for li, a, b in _leftover(s.words, u))
                                   for s, u in zip(samples, used)) >= max(2, len(samples) - 1)]
    return {"words": sorted(w for w in words if w), "free": keep}


def _fits(spot: dict[str, Any], ln: Line, a: int, b: int) -> bool:
    if ln.page != spot["page"] and not spot["lead"]:
        return False
    if spot["lead"]:
        s = _segment(ln, a)[0]
        return [label_key(w.text) for w in ln.words[s:s + len(spot["lead"])]] == spot["lead"]
    return abs(ln.words[a].x0 - spot["x"]) < 6 and abs(ln.words[a].y0 - spot["y"]) < 6


def unexplained(known: dict[str, Any], doc: DocumentWords, used: set[tuple[int, int]]) -> list[str]:
    words = set(known["words"]) | {""}
    out = []
    for li, a, b in _leftover(doc, used):
        ln = doc.lines[li]
        odd = [ln.words[k].text for k in range(a, b) if (li, k) not in used and label_key(ln.words[k].text) not in words]
        if odd and not any(_fits(f, ln, a, b) for f in known["free"]):
            out.append(ln.text(a, b))
    return out


# ----------------------------------------------------------------- reading


def can_read(body: dict[str, Any] | None) -> bool:
    return bool(body) and body.get("version") == VERSION and not body["open"] and bool(body["header"])


def read(dt: DocumentType, body: dict[str, Any], doc: DocumentWords) -> Reading:
    """The document by rules alone. Raises Declined rather than guess."""
    if doc.source != "text":
        raise Declined("no text layer")
    out = ExtractedDocument(document_type=dt.name)
    used: set[tuple[int, int]] = set()
    every: list[Span] = []
    for f in dt.header_fields:
        rule = body["header"].get(f.name)
        if rule is None:
            out.header[f.name] = FieldValue(value=None, confidence=0.95)
            continue
        v, spans = _run_header(f, rule, doc)
        if v is None and not rule["nullable"]:
            raise Declined(f"{f.name} was not found")
        if v is not None and "shapes" in rule and shape(str(v)) not in rule["shapes"]:
            raise Declined(f"{f.name}: {str(v)[:30]!r} does not look like earlier ones")
        if v is not None and f.type == "integer":
            v = int(v)
        used |= {(li, k) for li, a, b in spans for k in range(a, b)}
        every += spans
        out.header[f.name] = FieldValue(value=v, confidence=0.99 if v is not None else 0.95,
                                        page=doc.lines[spans[0][0]].page + 1 if spans else None, evidence=_text(doc, spans[0]) if spans else None)
    if body["table"]:
        out.lines, lines = _read_table(dt, body["table"], doc)
        used |= {(li, k) for li in lines for k in range(len(doc.lines[li].words))}
    out.line_resolved = [{} for _ in out.lines]
    bad = failed_checks(dt, body["checks"], out)
    if bad:
        raise Declined(bad[0])
    odd = unexplained(body["known"], doc, used)
    if odd:
        raise Declined(f"text not seen before: {odd[0][:60]!r}")
    return Reading(out, every)


def reproduces(dt: DocumentType, body: dict[str, Any], samples: list[Sample]) -> str | None:
    """None if reading by rules gives exactly the known values on every sample, else what went wrong."""
    for s in samples:
        try:
            got = read(dt, body, s.words).document
        except Declined as e:
            return str(e)
        for f in dt.header_fields:
            if not same_value(f.type, got.header[f.name].value, (s.document.header.get(f.name) or FieldValue()).value):
                return f"{f.name} differs"
        if len(got.lines) != len(s.document.lines):
            return "number of lines differs"
        for a, b in zip(got.lines, s.document.lines):
            for f in dt.line_item_fields:
                if not same_value(f.type, a[f.name].value, (b.get(f.name) or FieldValue()).value):
                    return f"lines.{f.name} differs"
    return None


# ----------------------------------------------------------------- hints for a model


def hints(body: dict[str, Any] | None) -> str:
    """Where things are on this form, in words, for a small model."""
    if not body:
        return ""
    out = []
    for name, rule in body["header"].items():
        r = rule["rules"][0]
        p = r["place"]
        if p["kind"] in ("right", "below"):
            where = f"{'after' if p['kind'] == 'right' else 'under'} \"{' '.join(p['label'])}\""
        elif p["kind"] == "at":
            where = "without a label, always at the same place"
        else:
            continue
        how = r.get("how") or []
        note = f", printed as {date(2026, 3, 25).strftime(how[1])} for 25 March 2026" if how and how[0] == "date" else ""
        out.append(f"- {name}: {where}{note}")
    if body["table"]:
        out.append(f"- line items: under the headings \"{body['table']['head']}\", ending before \"{' or '.join(body['table']['ends']) or 'the end'}\"")
    if body.get("example"):
        out.append("- line items of an earlier document, as printed:\n" + body["example"]["printed"])
        out.append("  were read as: " + json.dumps(body["example"]["read"], ensure_ascii=False, default=str))
    return "\n".join(out)
