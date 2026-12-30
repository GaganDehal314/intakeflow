"""Reading a known layout with rules a person can read, and turning feedback into such rules.

A layout is a printed form. Once a page is laid over the first example of its form (see clusters.py), every value stands
at a known place: on the row of a printed label, below one, in a column of the table, or next to a box that is ticked.
A rule names that place and how the text there becomes a value. Nothing here calls a model.

Two layers of rules apply to one document, and the closer one wins, field by field:

  this layout    where each value stands, and what people taught about this form
  all layouts    what holds on every form: "SKD" means skid, a note that says "liftgate" asks for one

A correction that is only true for one document changes that document and no rule.

ui/zones.js is the same reader in the browser, so the board can show what a rule would do before it is saved.
tests/test_zones.py holds the two to the same answers. Change them together.
"""

from __future__ import annotations

import re
from typing import Any

Row = list[list[Any]]  # words of one printed row, left to right: [text, x0, y0, x1, y1]
Rows = list[Row]

ADDRESS = ["name", "attention", "line1", "line2", "city", "state", "postal_code", "country", "phone"]
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
MARKS = {"X", "XX", "V", "✓", "✔", "☒", "☑"}


def norm(s: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def empty(v: Any) -> bool:
    return v is None or v == "" or (isinstance(v, dict) and not any(v.values()))


def same(kind: str, a: Any, b: Any) -> bool:
    """Whether two values are the same entry: case, spaces and punctuation do not count."""
    if kind == "boolean":
        return bool(a) == bool(b)
    if empty(a) or empty(b):
        return empty(a) and empty(b)
    if kind == "address":
        return isinstance(a, dict) and isinstance(b, dict) and all(norm(a.get(p) or "") == norm(b.get(p) or "") for p in ADDRESS)
    if kind in ("number", "integer"):
        return abs(float(a) - float(b)) < 1e-6
    return norm(a) == norm(b)


# ----------------------------------------------------------------- printed text -> value


def nums(text: str) -> list[float]:
    """Numbers as printed on US forms. A point with no digit before it is dirt on the paper, not a decimal point."""
    out = []
    for m in re.finditer(r"\d{1,3}(?:\s?,\s?\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?", text):
        out.append(float(re.sub(r"[,\s]", "", m.group())))
    return out


def day(text: str, order: str) -> str | None:
    t = text.upper()
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
    else:
        m = re.search(r"(\d{1,2})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?(\d{4}|\d{2})(?!\d)", t)
        if m:
            a, b, y = int(m[1]), int(m[2]), int(m[3])
            mo, d = (a, b) if order == "mdy" else (b, a)
        else:
            m = re.search(r"([A-Z]{3})[A-Z]*\.?\s?(\d{1,2}),?\s?(\d{4})", t)
            n = re.search(r"(\d{1,2})[-\s]?([A-Z]{3})[A-Z]*\.?,?[-\s]?(\d{4}|\d{2})(?!\d)", t)
            if m and m[1] in MONTHS:
                mo, d, y = MONTHS.index(m[1]) + 1, int(m[2]), int(m[3])
            elif n and n[2] in MONTHS:
                mo, d, y = MONTHS.index(n[2]) + 1, int(n[1]), int(n[3])
            else:
                return None
    y += 2000 if y < 100 else 0
    if not (1 <= mo <= 12 and 1 <= d <= 31 and 1990 <= y <= 2100):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def address(lines: list[str]) -> dict[str, Any] | None:
    """Name, street and city line of a US address block; None when it does not look like one."""
    items: list[str] = []
    for x in lines:
        for y in (x.split(",") if x.count(",") >= 2 else [x]):  # street and city on one line
            if y.strip(" ,."):
                items.append(y.strip(" ,."))
    for i in range(len(items) - 1, 0, -1):
        if re.fullmatch(r"[A-Z]{2}\.?\s*\d{5}(-\d{4})?", items[i]):
            items[i - 1:i + 1] = [f"{items[i - 1]}, {items[i]}"]
    city = re.compile(r"([A-Za-z .'\-]+?)[,.]?\s*\b([A-Z]{2})[.,]?\s*(\d{5})(?:-\d{4})?")
    end = next((i for i in range(len(items) - 1, 0, -1) if city.fullmatch(items[i])), None)
    if end is None:
        return None
    m, items = city.fullmatch(items[end]), items[:end + 1]
    assert m
    out: dict[str, Any] = dict.fromkeys(ADDRESS)
    out.update(city=m[1], state=m[2], postal_code=m[3])
    rest = items[:-1]
    street = next((i for i, x in enumerate(rest) if re.match(r"\d+\s?[A-Z]|P\.?\s?O\.?\s+Box|RR\s?\d", x, re.I)), None)
    if street is None or street > 2 or len(rest) - street > 2:
        return None
    if street:
        out["name"] = " ".join(rest[:street])
    out["line1"] = rest[street]
    if len(rest) > street + 1:
        out["line2"] = rest[street + 1]
    return out


def shape(s: str) -> str:
    """LS-26-4471 -> LS-##-####: numbers on one form keep their letters and their length."""
    return re.sub(r"\d", "#", s.upper())


def _like(form: str) -> str:
    return ("(?<![0-9])" if form[0] == "#" else "") + "".join(r"\d" if c == "#" else re.escape(c) for c in form) + "(?![0-9])"


# The order in which the law wants dangerous goods described: number, name, class, packing group (49 CFR 172.202).
HAZMAT = re.compile(r"\b((?:UN|NA)\s?\d{4})\b[^,]*,(?:[^,]*,)?\s*(\d(?:\.\d)?)\s*,?\s*(?:PG\s*(I{1,3}))?", re.I)


def convert(how: list[Any], text: str, spec: dict[str, Any], swaps: dict[str, Any]) -> Any:
    """The value a text stands for, or None."""
    kind, text = how[0], " ".join(text.split())
    if not text:
        return None
    if norm(text) in swaps:
        return swaps[norm(text)]
    if kind in ("num", "packs"):
        found = nums(text if kind == "num" else " ".join(re.findall(r"\(([^()]*)\)", text)))
        i = how[1] if how[1] >= 0 else len(found) + how[1]
        v = found[i] if 0 <= i < len(found) else None
        return None if v is None or (spec["type"] == "integer" and v != int(v)) else v
    if kind == "date":
        return day(text, how[1])
    if kind == "enum":
        words = [swaps.get(w, w) for w in (norm(re.sub(r"\d", "", x)) for x in text.split())]
        t = norm(text).replace("3RD", "THIRD")
        for v in spec["options"]:
            if v in words or norm(v) in t:
                return v
        return None
    if kind == "mark":
        return any(w.strip(" .|[]()").upper() in MARKS for w in text.split()) or None
    if kind == "digits":
        found = re.findall(r"\d+", text)
        return found[how[1]] if how[1] < len(found) else None
    if kind == "like":
        m = re.search(_like(how[1]), text.upper())
        return m.group() if m else None
    if kind == "hazmat":
        m = HAZMAT.search(text)
        return (m[how[1]] or None) if m else None
    if kind == "hazname":
        m = re.search(r"\b(?:UN|NA)\s?\d{4}\s*,\s*([^,]+),", text, re.I)
        return m[1].strip() if m else re.sub(r"\s*\([^()]*\)", "", text).strip() or None
    if kind == "paren":
        m = re.search(r"\(([^()]+)\)", text)
        return m[1] if m else None
    out = text.strip(" :;.,*|_$")
    if kind == "noparen":
        out = re.sub(r"\s*\([^()]*\)", "", out).strip()
    elif kind == "first":
        out = out.split(" ")[0]
    elif kind == "last":
        out = out.split(" ")[-1]
    elif kind == "rest":
        out = " ".join(out.split(" ")[1:])
    return out if norm(out) else None


def ways(spec: dict[str, Any], value: Any) -> list[list[Any]]:
    """How a text could become a value of this kind, the plainest first."""
    t = spec["type"]
    if t in ("number", "integer"):
        return [["num", 0], ["num", 1], ["num", 2], ["num", -1], ["packs", 0]]
    if t == "date":
        return [["date", "mdy"], ["date", "dmy"]]
    if t in ("enum", "boolean", "address"):
        return [[{"enum": "enum", "boolean": "mark", "address": "address"}[t]]]
    out = [["text"], ["hazmat", 1], ["hazmat", 2], ["hazmat", 3], ["digits", 0], ["digits", 1], ["hazname"], ["noparen"], ["paren"], ["first"], ["last"], ["rest"]]
    if value and len(re.findall(r"\d", str(value))) >= 5 and str(value).count(" ") < 2:  # a long number: its form is known, so ask for it
        out.insert(0, ["like", shape(str(value))])
    return out


def fits(spec: dict[str, Any], pairs: list[tuple[str, Any]], swaps: dict[str, Any]) -> list[list[Any]]:
    """The ways that turn every text into its value, and an absent value into nothing."""
    value = next((v for _, v in pairs if not empty(v)), None)
    out = []
    for how in ways(spec, value):
        got = [address(t.split("\n")) if how[0] == "address" else convert(how, t, spec, swaps) for t, _ in pairs]
        if all(same(spec["type"], g, v) for g, (_, v) in zip(got, pairs)):
            out.append(how)
    return out


# ----------------------------------------------------------------- places on the page


def mid(w: list[Any]) -> float:
    return (w[2] + w[4]) / 2


def _tail(raw: str, n: int) -> str:
    """What is left of a word after its first n letters and digits: scans glue a label to its value (UNITS5)."""
    for i, c in enumerate(raw):
        if n == 0:
            return raw[i:].lstrip(" :;.#")
        if norm(c):
            n -= 1
    return ""


def label_at(row: Row, label: str) -> list[tuple[int, int, str]]:
    """Where a label stands in a row: first word, last word, and what the scan glued to its end."""
    out = []
    for i in range(len(row)):
        got = ""
        for j in range(i, len(row)):
            before, got = len(got), got + norm(row[j][0])
            if got.startswith(label):
                out.append((i, j, _tail(row[j][0], len(label) - before) if len(got) > len(label) else ""))
                break
            if not label.startswith(got):
                break
    return out


def find_label(rows: Rows, label: str, at: list[float]) -> tuple[int, int, int, str] | None:
    """The row and words of a label, the copy nearest to where the example has it. It may move down with a longer table."""
    best, where = 1e9, None
    for r, row in enumerate(rows):
        for i, j, tail in label_at(row, label):
            dx, dy = abs(row[i][1] - at[0]), abs(mid(row[i]) - at[1])
            if dx <= 45 and 2 * dx + dy < best:
                best, where = 2 * dx + dy, (r, i, j, tail)
    return where


Hit = tuple[str, list[list[Any]]]  # the text, and the words it came from


def _join(rows: list[Row]) -> Hit:
    return "\n".join(" ".join(w[0] for w in r) for r in rows if r), [w for r in rows for w in r]


def take(place: dict[str, Any], rows: Rows, fixed: set[str]) -> Hit:
    """The words a place points at. `fixed`: the words of the form itself, where a value ends."""
    dx = dy = 0.0
    kind = place["kind"]
    if place.get("label"):
        hit = find_label(rows, place["label"], place["at"])
        if hit is None:
            if kind == "row":  # the label did not survive the scan: go by the place alone
                near = [w for row in rows for w in row if abs(mid(w) - place["at"][1]) <= 6 and place["x0"] - 4 <= w[1] < place["x1"]]
                return _join([_until(sorted(near, key=lambda w: w[1]), fixed)])
        else:
            r, i, j, tail = hit
            dx, dy = rows[r][i][1] - place["at"][0], mid(rows[r][i]) - place["at"][1]
            if kind == "row":
                x0, x1 = place["x0"] + dx, place["x1"] + dx
                if place["x0"] == place["end"]:  # the value follows its label
                    words = _until([w for w in rows[r][j + 1:] if w[1] < x1], fixed)
                    if words and not tail and words[0][1] - rows[r][j][3] > 170:  # nothing was filled in; this belongs to something else
                        words = []
                    return ((tail + " " + " ".join(w[0] for w in words)).strip(), [*([rows[r][j]] if tail else []), *words])
                return _join([_until([w for k, w in enumerate(rows[r]) if not i <= k <= j and x0 - 4 <= w[1] < x1], fixed)])
    x0, y0, x1, y1 = place["box"][0] + dx, place["box"][1] + dy, place["box"][2] + dx, place["box"][3] + dy
    skip = place.get("skip") or []
    return _join([[w for w in row if x0 - 4 <= w[1] < x1 and y0 <= mid(w) < y1 and norm(w[0]) not in skip] for row in rows])


def _until(words: Row, fixed: set[str]) -> Row:
    """A value ends where the form goes on: at its next printed word, or at a box to tick."""
    for k, w in enumerate(words):
        if k and (norm(w[0]) in fixed or w[0].strip(" .|[]()").upper() in MARKS or w[0] in "□☐"):
            return words[:k]
    return words


def ticked(place: dict[str, Any], rows: Rows) -> Hit:
    """Which of the printed options has a mark in front of it."""
    for value, label, x, y in place["options"]:
        for row in rows:
            for k, w in enumerate(row):
                near = abs(mid(w) - y) <= 14 and abs(w[1] - x) <= 30
                n = norm(w[0])
                if near and n in ("X" + label, "V" + label):
                    return value, [w]
                if near and n.startswith(label[:len(n)]) and len(n) >= min(3, len(label)) and k:
                    b = row[k - 1]
                    if (b[0].strip(" .|[]()").upper() in MARKS) and w[1] - b[3] < 14:
                        return value, [b, w]
    return "", []


# ----------------------------------------------------------------- the table


def table_rows(table: dict[str, Any], rows: Rows) -> list[list[list[Any]]]:
    """The words of each line item. A row starts where the key column has a number; wrapped text belongs to the row above."""
    head = find_label(rows, table["label"], table["at"])
    dy = mid(rows[head[0]][head[1]]) - table["at"][1] if head else 0.0
    top, bottom = table["y0"] + dy, 1e9
    for row in rows:
        for label, x in table["ends"]:
            for i, _, _ in label_at(row, label):
                if mid(row[i]) > top + 4 and abs(row[i][1] - x) < 45:
                    bottom = min(bottom, mid(row[i]) - 5)
    if bottom > 1e8:
        bottom = table["y1"] + dy
    words = [w for row in rows for w in row if top <= mid(w) < bottom]
    k0, k1 = table["key"]
    starts = sorted(mid(w) for w in words if k0 <= w[1] < k1 and nums(w[0]))
    firsts = [y for i, y in enumerate(starts) if i == 0 or y - starts[i - 1] > 5]
    out: list[list[list[Any]]] = [[] for _ in firsts]
    for w in words:
        i = max((n for n, y in enumerate(firsts) if mid(w) >= y - 4.5), default=None)
        if i is not None:
            out[i].append(w)
    return out


def cell(words: list[list[Any]], x0: float, x1: float) -> Hit:
    inside = [w for w in words if x0 <= w[1] < x1]
    lines: list[Row] = []
    for w in sorted(inside, key=mid):
        if lines and mid(w) - mid(lines[-1][0]) <= 5:
            lines[-1].append(w)
        else:
            lines.append([w])
    return _join([sorted(ln, key=lambda w: w[1]) for ln in lines])


# ----------------------------------------------------------------- reading


def swaps_for(field: str, own: list[dict[str, Any]], shared: list[dict[str, Any]]) -> dict[str, Any]:
    return {norm(t["text"]): t["value"] for t in [*shared, *own] if t["kind"] == "means" and t["field"] == field}


def _says(text: str, phrase: str) -> bool:
    return re.sub(r"[^A-Z0-9]+", " ", phrase.upper()).strip() in text


def _finish(name: str, spec: dict[str, Any], got: dict[str, Any], taught: list[tuple[str, dict[str, Any]]], page: str) -> dict[str, Any]:
    """What people taught beyond where a value stands: a phrase that settles it, or what an empty place means."""
    for kind in ("says", "blank"):
        for layer, t in taught:
            if t["field"] != name or t["kind"] != kind:
                continue
            if (kind == "says" and _says(page, t["text"])) or (kind == "blank" and empty(got["value"]) and not got.get("problem")):
                got = {**got, "value": t["value"], "by": layer, "rule": t["id"]}
                got.pop("problem", None)
                break
        if got.get("rule"):
            break
    if spec["type"] == "boolean" and got["value"] is None:
        got["value"] = False
    return got


def _value(name: str, spec: dict[str, Any], hit: Hit, how: list[Any], own: list[dict[str, Any]], shared: list[dict[str, Any]]) -> dict[str, Any]:
    text, words = hit
    v = address(text.split("\n")) if how[0] == "address" else convert(how, text, spec, swaps_for(name, own, shared))
    out: dict[str, Any] = {"value": v, "text": text, "words": words}
    if v is None and norm(text):
        out["problem"] = f"cannot read “{' '.join(text.split())[:40]}”"
    return out


def read(specs: dict[str, dict[str, dict[str, Any]]], rules: dict[str, Any], shared: list[dict[str, Any]], rows: Rows) -> dict[str, Any]:
    """One page by rules alone: {"header": {field: {value, text, words, ...}}, "lines": [{field: {...}}]}."""
    own = rules.get("taught", [])
    fixed = set(rules.get("fixed", []))
    taught = [("layout", t) for t in own] + [("all", t) for t in shared]
    page = " " + re.sub(r"[^A-Z0-9]+", " ", " ".join(w[0] for r in rows for w in r).upper()) + " "
    header: dict[str, Any] = {}
    for name, spec in specs["header"].items():
        rule = rules["header"].get(name)
        if rule is None:
            got: dict[str, Any] = {"value": None, "text": "", "words": []}
        elif rule["place"]["kind"] == "tick":
            v, words = ticked(rule["place"], rows)
            got = {"value": v if v != "" else None, "text": " ".join(w[0] for w in words), "words": words}
        else:
            got = _value(name, spec, take(rule["place"], rows, fixed), rule["how"], own, shared)
        header[name] = _finish(name, spec, got, taught, page)
    lines = []
    table = rules.get("table")
    for words in table_rows(table, rows) if table else []:
        line = {}
        for name, spec in specs["line"].items():
            c = table["fields"].get(name)
            got = _value(name, spec, cell(words, c["x0"], c["x1"]), c["how"], own, shared) if c else {"value": None, "text": "", "words": []}
            line[name] = _finish(name, spec, got, taught, "")
        lines.append(line)
    return {"header": header, "lines": lines}


# ----------------------------------------------------------------- from a known value to a rule


def _is_label(w: list[Any], labels: list[list[Any]]) -> bool:
    n = norm(w[0])
    return any(t == n and abs(w[1] - x) < 14 and abs(mid(w) - y) < 14 for t, x, y in labels)


def _label_run(row: Row, i: int, step: int, labels: list[list[Any]]) -> list[int]:
    """Label words that stand together, from word i to the left or to the right."""
    out: list[int] = []
    while 0 <= i < len(row) and _is_label(row[i], labels) and len(out) < 6:
        if out and abs(row[i][1] - row[out[-1]][3] if step > 0 else row[out[-1]][1] - row[i][3]) > 9:
            break
        out.append(i)
        i += step
    return sorted(out)


def _anchor(row: Row, ks: list[int]) -> dict[str, Any]:
    return {"label": "".join(norm(row[k][0]) for k in ks), "shown": " ".join(row[k][0] for k in ks).strip(" :"), "at": [row[ks[0]][1], round(mid(row[ks[0]]), 2)]}


def place_for(rows: Rows, words: list[list[Any]], labels: list[list[Any]], spec: dict[str, Any]) -> dict[str, Any]:
    """The place these words stand at, described by the printed form around them."""
    x0, y0 = min(w[1] for w in words), min(mid(w) for w in words)
    x1, y1 = max(w[3] for w in words), max(mid(w) for w in words)
    keys = {(w[1], w[2]) for w in words}
    labels = [q for q in labels if not any(q[0] == norm(w[0]) and abs(w[1] - q[1]) < 14 and abs(mid(w) - q[2]) < 14 for w in words)]
    r = next(i for i, row in enumerate(rows) if any((w[1], w[2]) in keys for w in row))
    row = rows[r]
    mine = [k for k, w in enumerate(row) if (w[1], w[2]) in keys]
    right = next((w[1] for w in row[mine[-1] + 1:]), 612.0)
    if y1 - y0 < 6 and spec["type"] != "address":
        runs, k = [], 0
        while k < len(row):
            run = _label_run(row, k, 1, labels) if k not in mine else []
            if run and len(norm("".join(row[q][0] for q in run))) >= 2:
                runs.append(run)
            k = run[-1] + 1 if run else k + 1
        left = [q for q in runs if q[-1] < mine[0]]
        if left and row[mine[0]][1] - row[left[-1][-1]][3] < 160 and not any(left[-1][-1] < q < mine[0] for q in range(len(row))):
            end = row[left[-1][-1]][3]
            return {"kind": "row", **_anchor(row, left[-1]), "end": end, "x0": end, "x1": 612.0 if right == 612 else max(x1 + 2, right - (16 if right - x1 > 24 else 3))}
        long = sorted((q for q in runs if len(norm("".join(row[z][0] for z in q))) >= 5), key=lambda q: abs(row[q[0]][1] - x0))
        if long:
            anchor = _anchor(row, long[0])
            return {"kind": "row", **anchor, "end": row[long[0][-1]][3], "x0": x0 - 14, "x1": min(right, x1 + 30) - 2}
    # Below a label: the nearest one above that stands over the value.
    best = None
    for q in range(r - 1, -1, -1):
        up = rows[q]
        if y0 - mid(up[0]) > 60:
            break
        for k, w in enumerate(up):
            if _is_label(w, labels) and not (k and _is_label(up[k - 1], labels) and w[1] - up[k - 1][3] <= 9):
                run = _label_run(up, k, 1, labels)
                if up[run[0]][1] < x1 + 6 and up[run[-1]][3] > x0 - 6:
                    best = (up, run)
                    break
                if spec["type"] == "address" and 0 <= up[run[0]][1] - x0 < 130 and mid(up[0]) < y0:
                    best = (up, run)  # a heading set in the middle over an address
                    break
        if best:
            break
    beside = [w[1] for row in rows for w in row if y0 - 4 <= mid(w) <= y1 + 4 and w[1] > x1 + 5 and (w[1], w[2]) not in keys]
    edge = max(x1 + 2, min(beside, default=616.0) - (12 if beside else 4))
    below = [mid(w) for row in rows for w in row if mid(w) > y1 + 5 and _is_label(w, labels) and w[1] < edge and w[3] > x0 - 4]
    most = y1 + (40 if spec["type"] == "string" else 14 if spec["type"] == "address" else 9)
    box = [x0 - 2, y0 - 6, edge, min([*(b - max(5, min(10, 0.35 * (b - y1))) for b in below), most])]  # a photo may sit some points off
    inside = [norm(w[0]) for row in rows for w in row if box[0] - 4 <= w[1] < box[2] and box[1] <= mid(w) < box[3] and _is_label(w, labels) and (w[1], w[2]) not in keys]
    skip = {"skip": sorted(set(inside))} if inside else {}
    if best:
        return {"kind": "below", **_anchor(*best), "box": box, **skip}
    return {"kind": "box", "box": box, **skip}


def words_of(rows: Rows, spec: dict[str, Any], value: Any, labels: list[list[Any]], lo: float = -1, hi: float = 1e9) -> list[list[list[Any]]]:
    """Every place where a known value is printed."""
    t = spec["type"]
    out: list[list[list[Any]]] = []
    if t == "address":
        name, street, zipc = norm(value.get("name") or ""), norm(value.get("line1") or ""), norm(value.get("postal_code") or "")
        for r, row in enumerate(rows):
            for i in range(len(row)):
                got = _from(row, i, name or street)
                if not got:
                    continue
                x, block = row[i][1], list(got)
                for nxt in rows[r + 1:]:
                    if mid(nxt[0]) - mid(block[-1]) > 32:
                        break
                    part = [w for k, w in enumerate(nxt) if w[1] >= x - 5]
                    if part and part[0][1] < x + 5:
                        run = part[:1]
                        for w in part[1:]:
                            if w[1] - run[-1][3] > 14:
                                break
                            run.append(w)
                        block += run
                    if zipc and zipc in norm("".join(w[0] for w in block)):
                        out.append(block)
                        break
        return out
    for row in rows:
        for i, w in enumerate(row):
            if not lo <= mid(w) < hi:
                continue
            if t in ("number", "integer"):
                if any(abs(v - float(value)) < 1e-6 for v in nums(w[0])):
                    out.append([w])
            elif t == "date":
                for n in (1, 2, 3):
                    s = " ".join(x[0] for x in row[i:i + n])
                    if i + n <= len(row) and value in (day(s, "mdy"), day(s, "dmy")):
                        out.append(row[i:i + n])
                        break
            else:
                want = norm(value).replace("3RD", "THIRD")
                got = _from(row, i, want)
                if got:
                    out.append(got)
    return out


def _from(row: Row, i: int, want: str) -> list[list[Any]] | None:
    got = ""
    for j in range(i, len(row)):
        got += norm(row[j][0])
        if got == want or (j == i and len(want) >= 5 and got.endswith(want)):
            return row[i:j + 1]
        if not want.startswith(got):
            return None
    return None


def rule_from(spec: dict[str, Any], rows: Rows, words: list[list[Any]], value: Any, labels: list[list[Any]], swaps: dict[str, Any],
              fixed: set[str],
              others: list[Rows] | None = None) -> tuple[dict[str, Any], float] | None:
    """The rule that reads this value from these words, or None when no way of reading gives it.

    Several ways may give the same value. The other pages of the group settle it: the first way that finds something
    on most of them is taken, so an order number that looks different for every customer is not tied to one form.
    """
    place = place_for(rows, words, labels, spec)
    found = fits(spec, [(take(place, rows, fixed)[0], value)], swaps)
    if not found:
        return None
    texts = [take(place, o, fixed)[0] for o in others or []]
    best, how = -1.0, found[0]
    for h in found:
        n = sum(not empty(address(t.split("\n")) if h[0] == "address" else convert(h, t, spec, swaps)) for t in texts) / (len(texts) or 1)
        if n > best + 0.25:
            best, how = n, h
    return {"place": place, "how": how}, max(best, 0.0)


def _tick_rule(name: str, spec: dict[str, Any], labels: list[list[Any]]) -> dict[str, Any] | None:
    if spec["type"] == "boolean":
        key = norm(name.split("_")[0])
        return next(({"place": {"kind": "tick", "options": [[True, t, x, y]]}, "how": ["mark"]} for t, x, y in labels if t == key), None)
    names = {v: norm(v.split("_")[0]) for v in spec["options"]}
    hits = {v: [(t, x, y) for t, x, y in labels if t in (n, {"THIRD": "3RD"}.get(n))] for v, n in names.items()}
    # The options stand together; the same word may also be in the small print.
    best: list[Any] = []
    for _, _, y in (h for hs in hits.values() for h in hs):
        near = [[v, *min(hs, key=lambda h: abs(h[2] - y))] for v, hs in hits.items() if hs]
        x = next(h[1] for hs in hits.values() for h in hs if h[2] == y)
        for options in ([o for o in near if abs(o[3] - y) < 8], [o for o in near if abs(o[2] - x) < 8 and abs(o[3] - y) < 60]):
            if len(options) > max(1, len(best)):
                best = options
    if not best:
        return None
    return {"place": {"kind": "tick", "options": best}, "how": ["mark"]}


def _affinity(spec: dict[str, Any], rule: dict[str, Any]) -> int:
    """How much the label of a place sounds like the field: a total and a driver's count are often the same number."""
    label = rule["place"].get("label", "")
    return sum(n for w, n in spec.get("words", {}).items() if w in label)


def _candidates(spec: dict[str, Any], rows: Rows, value: Any, labels: list[list[Any]], swaps: dict[str, Any],
                fixed: set[str], table: dict[str, Any] | None, others: list[Rows]) -> list[tuple[Any, dict[str, Any], tuple[float, float]]]:
    out = []
    for words in words_of(rows, spec, value, labels):
        if spec["type"] in ("string", "number", "integer") and all(_is_label(w, labels) for w in words):
            continue  # printed on every copy: part of the form, not a value
        made = rule_from(spec, rows, words, value, labels, swaps, fixed, others)
        if made:
            rule, share = made
            p = rule["place"]
            side = {"row": 0 if p.get("x0", 0) > p.get("at", [999])[0] else 1, "below": 2, "box": 3}[p["kind"]]
            if table and table["y0"] <= mid(words[0]) < table["y1"]:
                side += 10  # a number inside the table is a row's, not the total
            out.append(((side // 10, -_affinity(spec, rule) - 3 * share, side), rule, (words[0][1], words[0][2])))
    return sorted(out, key=lambda c: c[0])


def learn(specs: dict[str, dict[str, dict[str, Any]]], rows: Rows, known: dict[str, Any], labels: list[list[Any]], shared: list[dict[str, Any]],
          others: list[Rows]) -> dict[str, Any]:
    """The first rules of a layout, from one document whose values are known. `open` names the values no rule was found for.

    `others`: further pages of the group. Their values are not known; they only show whether a rule finds anything there.
    """
    choices = {norm(w) for spec in specs["header"].values() for v in spec["options"] for w in v.split("_")}
    fixed = {t for t, _, _ in labels if len(t) >= 4 and t not in choices and t[:3] not in MONTHS}
    out: dict[str, Any] = {"header": {}, "table": None, "taught": [], "open": [], "fixed": sorted(fixed)}
    out["table"] = _learn_table(specs["line"], rows, known.get("lines") or [], labels, out["open"])
    out["taught"] = out["table"].pop("means") if out["table"] else []
    found: dict[str, list[Any]] = {}
    for name, spec in specs["header"].items():
        value = known["header"].get(name)
        rule = _tick_rule(name, spec, labels) if spec["type"] in ("enum", "boolean") else None
        if rule:
            out["header"][name] = rule
        elif not empty(value) and spec["type"] != "boolean":
            found[name] = _candidates(spec, rows, value, labels, swaps_for(name, [], shared), fixed, out["table"], others)
            if not found[name]:
                out["open"].append(name)
    # Two fields never share one spot: the one that has a good second place moves.
    pick = {n: 0 for n, c in found.items() if c}
    for _ in range(20):
        spots: dict[Any, str] = {}
        clash = next(((spots[found[n][i][2]], n) for n, i in pick.items() if spots.setdefault(found[n][i][2], n) != n), None)
        if clash is None:
            break
        moves = []
        for n in clash:
            taken = {found[m][i][2] for m, i in pick.items() if m != n}
            j = next((j for j, c in enumerate(found[n]) if c[2] not in taken), None)
            if j is not None:
                moves.append((10 * (found[n][j][0][0] - found[n][pick[n]][0][0]) + found[n][j][0][1] - found[n][pick[n]][0][1], n, j))
        if not moves:
            break
        _, n, j = min(moves)
        pick[n] = j
    out["header"].update({n: found[n][i][1] for n, i in pick.items()})
    return out


def _learn_table(specs: dict[str, dict[str, Any]], rows: Rows, lines: list[dict[str, Any]], labels: list[list[Any]], missing: list[str]) -> dict[str, Any] | None:
    key = next((n for n in specs if specs[n]["type"] == "number" and specs[n]["required"]), None)
    if not lines or key is None:
        return None
    # The rows of the table: the ones that hold the key number of each line, in order.
    ys: list[float] = []
    kx: list[float] = []
    for ln in lines:
        text = next((n for n in specs if specs[n]["type"] == "string" and specs[n]["required"]), key)
        first = norm(str(ln.get(text) or "")).split(" ")[0][:6]
        spots = [w[0] for w in words_of(rows, specs[key], ln.get(key), labels, lo=(ys[-1] + 5 if ys else -1))]
        spots = [w for w in spots if not first or any(first in norm("".join(x[0] for x in r)) for r in rows if abs(mid(r[0]) - mid(w)) < 9)]
        if not spots:
            missing.append("lines")
            return None
        w = min(spots, key=mid)
        ys.append(mid(w))
        kx.append(w[1])
    head = next((r for r in reversed(rows) if mid(r[0]) < ys[0] - 5 and sum(_is_label(w, labels) for w in r) >= 3), None)
    if head is None:
        missing.append("lines")
        return None
    anchor = next(k for k, w in enumerate(head) if _is_label(w, labels))
    end = next((r for r in rows if mid(r[0]) > ys[-1] + 5 and any(_is_label(w, labels) for w in r)), None)
    y1 = mid(end[0]) - 5 if end else ys[-1] + 14
    body = [w for r in rows for w in r if ys[0] - 5 <= mid(w) < y1]
    # Columns: ranges across the page that no heading and no row crosses.
    marks = []
    for r in [head, *([w for w in r if ys[0] - 5 <= mid(w) < y1] for r in rows)]:
        for w in r:
            if marks and marks[-1][2] is r and w[1] - marks[-1][1] < (5 if r is head else 9):
                marks[-1][1] = w[3]
            else:
                marks.append([w[1], w[3], r])
    cols: list[list[float]] = []
    for a, b, _ in sorted(marks, key=lambda m: m[0]):
        if cols and a < cols[-1][1] + 1:
            cols[-1][1] = max(cols[-1][1], b)
        else:
            cols.append([a, b])
    cuts = [0.0] + [round((a[1] + b[0]) / 2, 1) for a, b in zip(cols, cols[1:])] + [620.0]
    ranges = list(zip(cuts, cuts[1:]))
    k = next(c for c in ranges if c[0] <= kx[0] < c[1])
    table: dict[str, Any] = {**_anchor(head, _label_run(head, anchor, 1, labels)), "y0": ys[0] - 6, "y1": y1, "key": list(k), "ends": [], "cols": [list(c) for c in ranges], "fields": {}, "means": []}
    if end:
        i = next(i for i, w in enumerate(end) if _is_label(w, labels))
        table["ends"] = [[_anchor(end, _label_run(end, i, 1, labels))["label"], end[i][1]]]
    parts = table_rows(table, rows)
    if len(parts) != len(lines) or not body:
        missing.append("lines")
        return None
    for name, spec in specs.items():
        values = [ln.get(name) for ln in lines]
        if spec["type"] == "boolean":
            values = [v or None for v in values]
        if all(empty(v) for v in values):
            continue
        heading = {c: norm("".join(w[0] for w in head if c[0] <= w[1] < c[1])) for c in ranges}
        best: tuple[Any, ...] | None = None
        for i, (a, b) in enumerate(ranges):
            pairs = [(cell(p, a, b)[0], v) for p, v in zip(parts, values)]
            found, words = fits(spec, pairs, {}), {}
            if not found and spec["type"] == "enum":  # an abbreviation: PLT is a pallet
                words = {norm(re.sub(r"[\d\s]", "", t)): v for t, v in pairs if v and re.fullmatch(r"\d*\s*[A-Za-z]{2,7}", t.strip())}
                found = fits(spec, pairs, words) if words else []
            taken = [f["how"] for f in table["fields"].values() if f["x0"] == a]
            how = next((h for h in found if h not in taken), found[0] if found else None)
            if how:
                sounds = sum(n for w, n in spec.get("words", {}).items() if w in heading[(a, b)])
                rank = (how[0] != "hazmat", how in taken, -sounds, i)
                if best is None or rank < best[0]:
                    best = (rank, a, b, how, words)
        if best:
            _, a, b, how, words = best
            table["fields"][name] = {"x0": a, "x1": b, "how": how}
            table["means"] += [{"id": f"{name}-{t}", "kind": "means", "field": name, "text": t, "value": v} for t, v in words.items()]
        else:
            missing.append(name)
    return table


# ----------------------------------------------------------------- trying a change


def plain(reading: dict[str, Any]) -> dict[str, Any]:
    return {"header": {k: f["value"] for k, f in reading["header"].items()}, "lines": [{k: f["value"] for k, f in ln.items()} for ln in reading["lines"]]}


def compare(specs: dict[str, dict[str, dict[str, Any]]], got: dict[str, Any], known: dict[str, Any]) -> dict[str, bool]:
    """For every value that is printed or was read: is it right? Keys are header.field and lines.n.field."""
    out: dict[str, bool] = {}
    for name, spec in specs["header"].items():
        a, b = got["header"].get(name), known["header"].get(name)
        if not (empty(a) and empty(b)):
            out[f"header.{name}"] = same(spec["type"], a, b)
    for i in range(max(len(got["lines"]), len(known["lines"]))):
        a_, b_ = (x[i] if i < len(x) else {} for x in (got["lines"], known["lines"]))
        for name, spec in specs["line"].items():
            a, b = a_.get(name), b_.get(name)
            if not (empty(a) and empty(b)):
                out[f"lines.{i}.{name}"] = same(spec["type"], a, b)
    return out
