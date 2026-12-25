"""A small machine learning reader: a linear model that says which field each word on the page belongs to.

It learns from documents that were already read (by the full model, or corrected by a person), runs on one CPU
core in well under a second, and costs nothing per document. It is not trusted alone. Its use is as a second
reader: where it and a small language model agree on a value, two unrelated methods found the same thing.

Needs the `ml` extra (scikit-learn).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from . import layouts as ly
from .config import DocumentType, FieldDef
from .models import ExtractedDocument, FieldValue, is_empty
from .words import DocumentWords, Line

NONE = "-"
_DATE = re.compile(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\W*$")
_PRICE = re.compile(r"[$€£]?-?[\d,.]*\d[.,]\d\d\W*$")


def available() -> bool:
    try:
        import sklearn  # noqa: F401
    except ImportError:
        return False
    return True


def _kind(t: str) -> str:
    if _DATE.match(t):
        return "DATE"
    if _PRICE.match(t):
        return "PRICE"
    if t.strip(".,:#()").isdigit():
        return f"INT{min(len(t), 7)}"
    if re.search(r"\d", t):
        return "MIX:" + re.sub(r"(.)\1+", r"\1", re.sub(r"[a-z]", "a", re.sub(r"[A-Z]", "A", re.sub(r"\d", "9", t))))[:8]
    return ly.label_key(t)[:14] or "PUNCT"


def _heads(lines: list[Line]) -> list[int | None]:
    """For every line, the nearest line above on the same page that looks like column headings."""
    out: list[int | None] = []
    last: int | None = None
    page = -1
    for i, ln in enumerate(lines):
        if ln.page != page:
            page, last = ln.page, None
        out.append(last)
        if len(ln.words) >= 5 and sum(bool(re.search(r"\d", w.text)) for w in ln.words) == 0 and ln.words[-1].x1 - ln.words[0].x0 > 200:
            last = i
    return out


def features(doc: DocumentWords) -> list[list[str]]:
    """One set of features per word, in reading order: what it looks like, what is around it, which column it is in."""
    out: list[list[str]] = []
    kinds = [[_kind(w.text) for w in ln.words] for ln in doc.lines]
    heads = _heads(doc.lines)
    # The first heading line of a page is the main table's; inner tables have their own below it.
    main: dict[int, int] = {}
    for h in heads:
        if h is not None:
            main.setdefault(doc.lines[h].page, h)
    for li, ln in enumerate(doc.lines):
        k = kinds[li]
        up = kinds[li - 1] if li and doc.lines[li - 1].page == ln.page else []
        up2 = kinds[li - 2] if li > 1 and doc.lines[li - 2].page == ln.page else []
        down = kinds[li + 1] if li + 1 < len(kinds) and doc.lines[li + 1].page == ln.page else []
        line = ["l0=" + " ".join(k[:2]), "l1=" + (k[0] if k else ""), "u0=" + " ".join(up[:2]), "v0=" + " ".join(up2[:1]), "d0=" + " ".join(down[:2]), f"n={min(len(k), 12) // 2}",
                f"p={min(ln.page, 1)}", f"dates={k.count('DATE')}", f"prices={k.count('PRICE')}"]
        seg_of = {i: (a, b, s) for s, (a, b) in enumerate(ln.segments) for i in range(a, b)}
        for i, w in enumerate(ln.words):
            a, b, s = seg_of.get(i, (i, i + 1, 0))
            f = [*line, "k=" + k[i], "k-1=" + (k[i - 1] if i else "^"), "k-2=" + (k[i - 2] if i > 1 else "^"), "k+1=" + (k[i + 1] if i + 1 < len(k) else "$"),
                 "k+2=" + (k[i + 2] if i + 2 < len(k) else "$"), f"s={min(s, 8)}", f"i={min(i, 9)}", f"in={min(i - a, 4)}", f"x={int(w.x0 // 25)}", f"xx={int(w.x1 // 25)}", f"y={int(w.y0 // 80)}"]
            before = [x for x in k[:i] if x.isupper() and not x.startswith(("INT", "MIX", "DATE", "PRICE"))]
            left = " ".join(k[max(0, a - 3):a]) if i - a < 6 else ""
            f += ["left=" + left, "lab=" + (before[-1] if before else ""), "lab2=" + " ".join(before[-2:])]
            for tag, h in (("h", heads[li]), ("m", main.get(ln.page))):
                if h is None or h >= li:
                    continue
                near = min(doc.lines[h].words, key=lambda q: max(q.x0 - w.x1, w.x0 - q.x1, 0) + 0.01 * abs(q.x0 - w.x0))
                hw = ly.label_key(near.text)
                f += [f"{tag}={hw}", f"{tag}k={hw}|{k[i][:5]}", f"{tag}l={hw}|{'' if not k else k[0][:5]}|{min(li - h, 3)}"]
            if li:
                for j in range(li - 1, max(-1, li - 4), -1):
                    if doc.lines[j].page != ln.page:
                        break
                    over = [ly.label_key(q.text) for q in doc.lines[j].words if q.x0 < w.x1 + 2 and q.x1 > w.x0 - 2]
                    if over:
                        f += ["over=" + over[0], f"overk={over[0]}|{k[i][:5]}"]
                        break
            f += [f"kx={k[i][:5]}|{int(w.x0 // 25)}", f"kl={k[i][:5]}|{' '.join(k[:2])}", f"labk={before[-1] if before else ''}|{k[i][:5]}"]
            out.append(f)
    return out


def targets(dt: DocumentType, doc: DocumentWords, known: ExtractedDocument) -> list[str]:
    """The field of every word of a document whose values are known."""
    tag: dict[tuple[int, int], str] = {}
    for f in dt.header_fields:
        v = known.header.get(f.name)
        if v and not is_empty(v.value) and f.type not in ("enum", "boolean", "address"):
            for li, a, b in ly._spans_of(doc, f, v.value, v.evidence):
                for i in range(a, b):
                    tag.setdefault((li, i), "H:" + f.name)
    for _, spots in ly.row_spans(dt, doc, known):
        for name, (li, a, b) in spots.items():
            for i in range(a, b):
                tag[(li, i)] = "L:" + name
    return [tag.get((li, i), NONE) for li, ln in enumerate(doc.lines) for i in range(len(ln.words))]


def _hasher() -> Any:
    from sklearn.feature_extraction import FeatureHasher

    return FeatureHasher(2**16, input_type="string", alternate_sign=False)


@dataclass
class Tagger:
    """A trained model for one document type."""

    model: Any = None
    vectorizer: Any = None
    documents: int = 0
    stats: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def train(cls, dt: DocumentType, samples: list[tuple[DocumentWords, ExtractedDocument]]) -> Tagger:
        import numpy as np
        from sklearn.linear_model import SGDClassifier

        x: list[list[str]] = []
        y: list[str] = []
        for doc, known in samples:
            x += features(doc)
            y += targets(dt, doc, known)
        vec = _hasher()
        model = SGDClassifier(loss="log_loss", alpha=1e-6, max_iter=12, tol=None, average=True, random_state=0)
        model.fit(vec.transform(x).astype(np.float64), y)
        return cls(model, vec, len(samples))

    def read(self, dt: DocumentType, doc: DocumentWords) -> ExtractedDocument:
        out = ExtractedDocument(document_type=dt.name, header={f.name: FieldValue(value=None, confidence=0.0) for f in dt.header_fields})
        feats = features(doc)
        if not feats:
            return out
        p = self.model.predict_proba(self.vectorizer.transform(feats))
        classes = list(self.model.classes_)
        best = p.argmax(axis=1)
        hf = {"H:" + f.name: f for f in dt.header_fields}
        lf = {"L:" + f.name: f for f in dt.line_item_fields}
        votes: dict[str, dict[str, list]] = defaultdict(dict)
        rows: list[dict[str, FieldValue]] = []
        at: dict[str, int] = {}
        k = 0
        for li, ln in enumerate(doc.lines):
            tags = [(classes[best[k + i]], float(p[k + i, best[k + i]])) for i in range(len(ln.words))]
            k += len(ln.words)
            i = 0
            while i < len(tags):
                j = i + 1
                while j < len(tags) and tags[j][0] == tags[i][0]:
                    j += 1
                name, sure = tags[i][0], min(t[1] for t in tags[i:j])
                text = ln.text(i, j)
                if name in hf:
                    v = _value(hf[name], text)
                    if not is_empty(v):
                        slot = votes[name].setdefault(ly.norm(v), [0.0, v, sure, ln.page, text])
                        slot[0] += sure
                        slot[2] = max(slot[2], sure)
                elif name in lf:
                    f = lf[name]
                    v = _value(f, text)
                    if not is_empty(v):
                        cur = rows[-1] if rows else None
                        # Text of a field goes on over the next printed lines; a second code (a line or item number) starts a new row.
                        wraps = f.type == "string" and 0 < li - at.get(f.name, li) <= 2 and not (is_code(text) and cur and is_code(str(cur[f.name].value)))
                        if cur is None or (f.name in cur and not wraps):
                            cur = {}
                            rows.append(cur)
                            at = {}
                        if f.name in cur:  # wrapped text
                            cur[f.name].value = f"{cur[f.name].value} {v}"
                        else:
                            cur[f.name] = FieldValue(value=v, confidence=round(sure, 3), page=ln.page + 1, evidence=text)
                        at[f.name] = li
                i = j
        for name, found in votes.items():
            total, v, sure, page, text = max(found.values(), key=lambda s: s[0])
            out.header[hf[name].name] = FieldValue(value=v, confidence=round(min(sure, total / sum(s[0] for s in found.values())), 3), page=page + 1, evidence=text)
        need = [f.name for f in dt.line_item_fields if f.required]
        for row in rows:
            if sum(n in row for n in need) * 2 >= len(need):
                out.lines.append({f.name: row.get(f.name) or FieldValue(value=None, confidence=0.0) for f in dt.line_item_fields})
        out.line_resolved = [{} for _ in out.lines]
        return out


def is_code(text: str) -> bool:
    """A number or code, as opposed to words."""
    return any(c.isdigit() for c in text) and " " not in text.strip()


def _value(f: FieldDef, text: str) -> Any:
    if f.type in ("number", "integer"):
        n = ly.numbers(text)
        return n[0] if n else None
    if f.type == "date":
        for m in ly.DATE.finditer(text):
            for fmt in ly.DATE_FORMATS:
                d = ly.to_date(m.group(), fmt)
                if d:
                    return d
        return None
    return text.strip(" :;,") or None
