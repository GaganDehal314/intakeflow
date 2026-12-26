"""Compare a reading with what people marked on the page.

The annotators marked the printed text, so a value counts as right when it says the same as one of the marks:
dates and amounts by value, texts without regard to case and punctuation, and a text that contains the other
(a program is often printed twice, a station with its owner's name) also counts. The marked texts themselves come from
OCR and often have a wrong letter or a cut end, so names count from 60% likeness; numbers, dates and contract numbers
must be exact. Fields nobody marked are not scored. Marks that are wrong on the page are listed in corrections.json.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from intakeflow import layouts as ly
from intakeflow.config import DocumentType, FieldDef
from intakeflow.models import ExtractedDocument, is_empty
from intakeflow.words import WIDTH, DocumentWords

EXACT = {"contract_number"}


def value(f: FieldDef, text: str) -> Any:
    if f.type == "date":
        return next((d for m in ly.DATE.finditer(text) for d in [ly.to_date(m.group(), "%m/%d/%y") or ly.to_date(m.group(), "%m/%d/%Y")] if d), None)
    if f.type == "number":
        n = ly.numbers(text)
        return n[0] if n else None
    return ly.norm(text) or None


def right(f: FieldDef, got: Any, marks: list[str], page: Any = None) -> bool:
    """page: finds text on the printed page. A name with the time from the next column added to it is wrong, however alike."""
    if is_empty(got):
        return False
    if page is not None and page.crosses(f, got) and not any(ly.norm(got) == value(f, t) for t in marks):
        return False
    for text in marks:
        want = value(f, text)
        if want is None:
            continue
        if f.type == "number":
            if abs(float(got) - want) < 0.006:
                return True
        elif f.type == "date":
            if str(got)[:10] == want:
                return True
        else:
            g = ly.norm(got)
            if g == want or (min(len(g), len(want)) >= 3 and (g in want or want in g)):
                return True
            if f.name not in EXACT and SequenceMatcher(None, g, want, autojunk=False).ratio() >= 0.6:
                return True
    return False


@dataclass
class Marks:
    total: int = 0  # values that people marked
    right: int = 0
    wrong: list[tuple[str, Any, str]] = field(default_factory=list)  # path, read, marked
    lines: int = 0
    missed: int = 0  # marked lines that were not read
    extra: int = 0  # lines read that nobody marked

    @property
    def perfect(self) -> bool:
        return not self.wrong and not self.missed and not self.extra


def printed_numbers(doc: dict, words: DocumentWords) -> None:
    """Add to every mark the line number printed beside it. The annotators did not mark line numbers, but they tell
    whether two marks are two lines or one line that a page break cut in two."""
    for x in doc["lines"]:
        page, y = x["at"][0], x["at"][1]
        best = None
        for ln in words.lines:
            if ln.page != page:
                continue
            gap = abs(min(w.y0 for w in ln.words) - y * WIDTH * doc["tall"][page])
            lead = next((w.text for w in ln.words[:3] if re.fullmatch(r"\d{1,3}(\.\d+)?", w.text) and w.x0 < 90), None)
            if lead and gap < 9 and (best is None or gap < best[0]):
                best = (gap, lead)
        x["line_number"] = best[1] if best else None


def marked_lines(doc: dict) -> list[dict]:
    """Whole lines only: where a page break cuts a line in two, the annotators marked both pieces. The second piece repeats the
    line number, or has none and is missing what the other lines have (amount, program or dates)."""
    lines: list[dict] = []
    full = Counter(n for x in doc["lines"] for n in ("program", "amount", "start_date") if x.get(n))
    usual = [n for n in ("program", "amount", "start_date") if full[n] > len(doc["lines"]) / 2]
    for x in doc["lines"]:
        last = lines[-1] if lines else None
        new_page = last is not None and x["at"][0] > last["at"][0]
        no, before = x.get("line_number"), last.get("line_number") if last else None
        again = new_page and no is not None and no == before
        rest = new_page and no is None and any(not x.get(n) for n in usual)
        cut = new_page and no is None and any(not last.get(n) for n in usual) and (not x.get("program") or ly.norm(x["program"]) == ly.norm(last.get("program", "")))
        if again or rest or cut:
            lines[-1] = {**x, **last}
        elif x.get("program") or x.get("amount"):
            lines.append(x)
    return lines


def correct(doc: dict, fix: dict | None) -> dict:
    """The marks to score against: whole lines, with the mistakes of the annotators put right (corrections.json)."""
    lines, fix = marked_lines(doc), fix or {}
    for path, text in fix.get("set", {}).items():
        n, name = path.split(".")
        lines[int(n) - 1][name] = text
    ignore, pages = set(fix.get("ignore", [])), {p - 1 for p in fix.get("drop_pages", [])}
    lines = [{k: v for k, v in x.items() if k not in ignore} for i, x in enumerate(lines, 1) if i not in fix.get("drop", []) and x["at"][0] not in pages]
    header = {k: [*v, *([fix["also"][k]] if k in fix.get("also", {}) else [])] for k, v in doc["header"].items()}
    return {**doc, "header": header, "lines": lines, "unmarked": fix.get("unmarked", 0)}


def compare(dt: DocumentType, doc: dict, got: ExtractedDocument, page: Any = None) -> Marks:
    m = Marks()
    for f in dt.header_fields:
        marks = [t for t in doc["header"].get(f.name, []) if value(f, t) is not None]
        if not marks:
            continue
        m.total += 1
        v = got.header.get(f.name)
        if v and right(f, v.value, marks, page):
            m.right += 1
        else:
            m.wrong.append((f.name, v.value if v else None, marks[0]))
    fields = [f for f in dt.line_item_fields if f.name != "line_number"]
    want = doc["lines"]
    m.lines = len(want)
    cell = lambda row, f: row[f.name].value if f.name in row else None  # noqa: E731
    score = [[sum(f.name in w and right(f, cell(g, f), [w[f.name]]) for f in fields) for g in got.lines] for w in want]
    n, k = len(want), len(got.lines)
    best = [[0.0] * (k + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(k - 1, -1, -1):
            pair = best[i + 1][j + 1] + score[i][j] + 0.01 if score[i][j] else -1.0
            best[i][j] = max(pair, best[i + 1][j], best[i][j + 1])
    i = j = 0
    pairs: list[tuple[int, int | None]] = []
    while i < n:
        if j < k and score[i][j] and abs(best[i][j] - (best[i + 1][j + 1] + score[i][j] + 0.01)) < 1e-9:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif j < k and best[i][j] == best[i][j + 1]:
            j += 1
        else:
            pairs.append((i, None))
            i += 1
    m.missed = sum(j is None for _, j in pairs)
    m.extra = max(0, k - (n - m.missed) - doc.get("unmarked", 0))
    for i, j in pairs:
        for f in fields:
            if f.name not in want[i] or value(f, want[i][f.name]) is None:
                continue
            m.total += 1
            v = cell(got.lines[j], f) if j is not None else None
            if right(f, v, [want[i][f.name]], page):
                m.right += 1
            else:
                m.wrong.append((f"line {i + 1}.{f.name}", v, want[i][f.name]))
    return m
