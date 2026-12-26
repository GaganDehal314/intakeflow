"""Excel and CSV lists, read by code.

A list with a clear heading needs no model: every cell is exact, 3,000 lines take a second and cost nothing. The rule is
that nothing is dropped in silence. A row that is not understood is reported, a sheet whose heading is not clear goes to
the normal reading, and a size that Excel has turned into a date (3/8 becomes 8 March) is never guessed.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from intakeflow.config import DocumentType
from intakeflow.models import ExtractedDocument, FieldValue

# What a column heading means. The first list a heading matches wins, so the specific ones come first.
COLUMNS: list[tuple[str, str]] = [
    ("line_number", r"(line|ln|item|pos|position|row|seq)( ?(no|num|number))?|no|#|s ?no|sr ?no"),
    ("their_part_number", r"(your customer|customer|cust|buyer|our|my|internal|stock|sku|supplier|vendor|seller)( ?(part|item|material|stock|product|sku))? ?(no|num|number|code|id)?|material( ?(no|num|number|code))?"),
    ("maker_part_number", r"(mfr|mfg|manufacturer|maker|oem|mfgr|brand)s? ?(part|item|model|cat|catalog)? ?(no|num|number|code)|mpn|model( ?(no|num|number))?|cat(alog)? ?(no|num|number)"),
    ("our_part_number", r"(your|distributor)( ?(part|item|stock|product))? ?(no|num|number|code|id)?"),
    ("maker", r"mfr|mfg|manufacturer|maker|brand|make"),
    ("their_part_number", r"(part|item|product|article|pn|p n|sku|stock|component)s? ?(no|num|number|code|id)?"),
    ("description", r"(item |part |product |material |goods )?(description|desc|descr|details?|specification|spec)s?( of (goods|item|material)s?)?|item name|product name|item|product|material|part"),
    ("quantity", r"(order|req|required|requested|quote|qty|quantity|needed|total)? ?(qty|quantity|quan|qnty|needed|required)( ?(req|required|needed|ordered|ea|each|pcs))?|pcs|pieces|annual usage|eau"),
    ("price_per", r"(price )?(per|price unit|price per|price uom|per unit)"),
    ("uom", r"uom|u m|um|unit|units|unit of measure|unit measure|uofm|measure|pack|packing"),
    ("extension", r"(ext|extended|line|total)( ?(price|amount|amt|total|cost|value))?|amount|amt"),
    ("unit_price", r"(unit|net|our|target|quoted|each|ea|your)? ?(price|cost|rate)( ?(each|ea|usd|unit))?"),
    ("required_date", r"(required|need|due|delivery|ship|want|requested|promise)( ?(by|date|on))+|needed by|required by|eta"),
    ("lead_time_days", r"lead ?time( ?(days|in days))?|lt( days)?|delivery days"),
    ("min_quantity", r"(min|minimum|moq)( ?(order|qty|quantity|order qty))*"),
    ("line_note", r"notes?|comments?|remarks?"),
]
LABELS: dict[str, str] = {
    "po_number": r"(purchase order|p\.?o\.?|order)\s*(no|num|number|#)?\.?", "request_number": r"(rfq|request|inquiry|enquiry|quote request|quotation request|req|bid)\s*(no|num|number|#|ref|reference)?\.?",
    "quote_number": r"(quote|quotation|offer|your quote|our quote)\s*(no|num|number|#|ref)?\.?", "po_date": r"((order|po|p\.o\.)\s*)?date", "request_date": r"((rfq|request|inquiry)\s*)?date", "quote_date": r"((quote|quotation|offer)\s*)?date",
    "customer_name": r"(customer|company|buyer|bill to|from|account)( name)?", "supplier_name": r"(supplier|vendor|seller|company|from)( name)?", "contact_name": r"(contact|attn|attention|requested by|buyer name|name)", "contact_email": r"e-?mail",
    "ship_to": r"(ship to|deliver to|delivery address|ship-to)( address)?", "required_date": r"(required|need|due|delivery|requested)( by| date| delivery date)*", "requested_delivery_date": r"(required|need|due|delivery|requested)( by| date| delivery date)*",
    "respond_by": r"(respond|reply|quote|bid)( by| due| due by| due date)+", "valid_until": r"(valid|validity|expires|expiry|good)( until| thru| through| to| date)*", "order_total": r"(grand |order )?total( amount| usd)?",
}
_NO = r"\s*(?:no|num|number|ref)?\s*[.:#]*\s*([A-Z0-9][A-Z0-9./-]*\d[A-Z0-9/-]*)\b"  # a number has a digit, and more than one character
TITLE_NUMBERS = {"quote_number": r"\b(?:quotation|quote|offer)\b" + _NO, "request_number": r"\b(?:rfq|request for quotation|inquiry|enquiry|bid list|bid)\b" + _NO, "po_number": r"\b(?:purchase order|p\.?o\.?)(?![a-z])" + _NO}
NUMBERS, DATES = {"quantity", "unit_price", "extension", "lead_time_days", "min_quantity", "order_total"}, {"required_date", "po_date", "request_date", "quote_date", "respond_by", "valid_until", "requested_delivery_date"}


@dataclass
class Sheet:
    name: str
    rows: list[list[Any]]
    hidden: set[int] = field(default_factory=set)


@dataclass
class SheetDocument:
    header: dict[str, FieldValue] = field(default_factory=dict)
    lines: list[dict[str, FieldValue]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[tuple[str, str | None]] = field(default_factory=list)  # (what a person has to look at, field)
    words: str = ""  # everything outside the table, to tell what kind of document this is
    columns: set[str] = field(default_factory=set)


def open_sheets(data: bytes, filename: str) -> list[Sheet]:
    if filename.lower().endswith(".csv"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
        try:
            dialect: Any = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [Sheet("", [list(r) for r in csv.reader(io.StringIO(text), dialect)])]
    import openpyxl
    from intakeflow.office import _check_zip

    _check_zip(data)
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    out = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        out.append(Sheet(ws.title, [list(r) for r in ws.iter_rows(values_only=True)], {i - 1 for i, d in ws.row_dimensions.items() if d.hidden}))
    return out


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, datetime):
        return v.date().isoformat()
    return re.sub(r"\s+", " ", str(v)).strip()


def _heading(v: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9# ]", " ", _text(v).lower())).strip()


def _columns(row: list[Any]) -> dict[int, str]:
    """Column index -> field for a heading row. {} when it is none."""
    got: dict[int, str] = {}
    for i, v in enumerate(row):
        h = _heading(v)
        if not h or isinstance(v, (int, float, datetime)) or len(h) > 40:
            continue
        for name, pattern in COLUMNS:
            if name not in got.values() and re.fullmatch(pattern, h):
                got[i] = name
                break
    names = set(got.values())
    if "line_number" in names and not names & {"description", "their_part_number", "maker_part_number", "our_part_number"}:
        i = next(k for k, n in got.items() if n == "line_number")  # a column headed only "Item" holds the goods
        if _heading(row[i]) == "item":
            got[i] = "description"
            names = set(got.values())
    return got if names & {"quantity", "unit_price"} and names & {"description", "their_part_number", "maker_part_number", "our_part_number"} else {}


def _number(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[$€£\s]|USD", "", str(v))
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?|-?\d+(\.\d+)?|-?\.\d+", s):
        return float(s.replace(",", ""))
    return None


def _date(v: Any) -> str | None:
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10]
    s = _text(v)
    for f in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, f).date().isoformat()  # noqa: DTZ007
        except ValueError:
            continue
    return None


def cell_name(sheet: str, r: int, c: int) -> str:
    col = ""
    c += 1
    while c:
        c, k = divmod(c - 1, 26)
        col = chr(65 + k) + col
    return f"{sheet + '!' if sheet else ''}{col}{r + 1}"


def _value(name: str, v: Any, at: str, out: SheetDocument, where: str) -> FieldValue:
    if name in NUMBERS:
        n = _number(v)
        if n is None and _text(v):
            m = re.fullmatch(r"([\d,.]+)\s*([A-Za-z]+)\.?", _text(v)) if name == "quantity" else None  # '50 pcs', '2 boxes'
            if m and (n := _number(m[1])) is not None:
                return FieldValue(value=int(n) if n.is_integer() else n, confidence=1.0, evidence=f"{at}: {_text(v)}")
            out.problems.append((f"cell {at} says \"{_text(v)}\", which is not a number", where))
        return FieldValue(value=int(n) if n is not None and n.is_integer() else n, confidence=1.0 if n is not None else 0.0, evidence=f"{at}: {_text(v)}")
    if name in DATES:
        d = _date(v)
        if d is None:
            out.problems.append((f"cell {at} says \"{_text(v)}\", which is not a clear date", where))
        return FieldValue(value=d, confidence=1.0 if d else 0.0, evidence=f"{at}: {_text(v)}")
    if isinstance(v, (datetime, date)):  # Excel took a size or a part number for a date
        out.problems.append((f"Excel turned cell {at} into the date {_text(v)}; it was probably a size such as 3/8", where))
        return FieldValue(value=_text(v), confidence=0.2, evidence=at)
    return FieldValue(value=_text(v), confidence=1.0, evidence=f"{at}: {_text(v)}"[:200])


def read_sheets(sheets: list[Sheet]) -> SheetDocument | None:
    """None when there is no heading we are sure about: then the file is read like any other document."""
    out = SheetDocument()
    for sh in sheets:
        filled = [(r, row) for r, row in enumerate(sh.rows) if any(_text(v) for v in row)]
        head = next(((r, cols) for r, row in filled[:40] if (cols := _columns(row))), None)
        if head is None:
            if len(filled) > 3:
                return None  # a sheet we do not understand may hold lines
            out.notes += [" ".join(_text(v) for v in row if _text(v)) for _, row in filled]
            continue
        top, cols = head
        out.columns |= set(cols.values())
        above = [(r, row) for r, row in filled if r < top]
        out.words += " ".join(_text(v) for _, row in above for v in row if _text(v)) + " "
        _labels(sh, above, out)
        for r, row in filled:
            if r > top:
                _row(sh, r, row, cols, out)
        hidden = [r for r, _ in filled if r > top and r in sh.hidden]
        if hidden:
            out.problems.append((f"{len(hidden)} row{'s are' if len(hidden) > 1 else ' is'} hidden in the spreadsheet and {'were' if len(hidden) > 1 else 'was'} read as well (row {', '.join(str(r + 1) for r in hidden[:8])})", None))
    return out if out.lines else None


def _labels(sh: Sheet, rows: list[tuple[int, list[Any]]], out: SheetDocument) -> None:
    for r, row in rows:
        cells = [(c, v) for c, v in enumerate(row) if _text(v)]
        used = set()
        for k, (c, v) in enumerate(cells):
            if c in used:
                continue
            label, _, rest = _text(v).partition(":")
            value: Any = rest.strip()
            at = c
            if not value and k + 1 < len(cells):
                at, value = cells[k + 1]
            names = [n for n, p in LABELS.items() if re.fullmatch(p, label.strip(), re.I)]
            if names and _text(value):
                for n in names:
                    if n not in out.header:
                        out.header[n] = FieldValue(value=value, confidence=1.0, evidence=cell_name(sh.name, r, at))
                used |= {c, at}
        for c, v in cells:  # 'Continental Bearing - quotation Q-88012' in one cell
            for name, pattern in TITLE_NUMBERS.items():
                if c not in used and name not in out.header and (m := re.search(pattern, _text(v), re.I)):
                    out.header[name] = FieldValue(value=m[1], confidence=1.0, evidence=f"{cell_name(sh.name, r, c)}: {_text(v)}"[:200])
        rest_of_row = " ".join(_text(v) for c, v in cells if c not in used)
        if rest_of_row:
            out.notes.append(rest_of_row)


def _row(sh: Sheet, r: int, row: list[Any], cols: dict[int, str], out: SheetDocument) -> None:
    cells = {cols[c]: (c, v) for c, v in enumerate(row) if c in cols and _text(v)}
    other = [_text(v) for c, v in enumerate(row) if c not in cols and _text(v)]
    goods = {k for k in cells if k in ("description", "their_part_number", "maker_part_number", "our_part_number")}
    if _columns(row):  # the heading again, at a page break
        return
    everything = " ".join(_text(v) for v in row if _text(v))
    if re.match(r"(sub|grand|order)?[ -]?total\b", everything, re.I) or (not goods and re.search(r"\btotal\b", everything, re.I)):
        n = next((x for v in reversed(row) if (x := _number(v)) is not None), None)
        if n is not None and not re.match("sub", everything, re.I):
            out.header["order_total"] = FieldValue(value=n, confidence=1.0, evidence=cell_name(sh.name, r, 0))
        return
    if not goods or (len(goods) == 1 and len(cells) == 1 and not other):
        out.notes.append(everything)
        out.problems.append((f"row {r + 1} was not read as a line: \"{everything[:120]}\"", None))
        return
    i = len(out.lines)
    line = {}
    for name, (c, v) in cells.items():
        line[name] = _value(name, v, cell_name(sh.name, r, c), out, f"lines[{i}].{name}")
        if name == "quantity" and "uom" not in cells and (m := re.fullmatch(r"[\d,.]+\s*([A-Za-z]+)\.?", _text(v))):
            line["uom"] = FieldValue(value=m[1], confidence=1.0, evidence=cell_name(sh.name, r, c))
    if other:
        line["line_note"] = FieldValue(value=" ".join([*([str(line["line_note"].value)] if "line_note" in line else []), *other]), confidence=1.0)
    out.lines.append(line)


def kind_of(doc: SheetDocument, subject: str, body: str, filename: str, from_supplier: bool, quote: str, order: str, supplier: str) -> str | None:
    """The document type, when the words leave no doubt."""
    text = " ".join([doc.words, subject, filename.replace("_", " ").replace("-", " ")]).lower()
    asks = bool(re.search(r"\b(rfq|request for (a )?(quote|quotation|price)|please quote|quote request|pricing request|inquiry|enquiry|need (a )?(quote|pricing|price)|bid request)\b", text + " " + body.lower()[:1500]))
    buys = bool(re.search(r"\b(purchase order|po ?#?\d+|p\.o\.|order number)\b", text)) or "po_number" in doc.header and not asks
    if from_supplier:
        return supplier if "unit_price" in doc.columns and not buys else None
    if "quantity" not in doc.columns:
        return None  # a price list from somebody we do not know as a supplier: not a request
    if asks and not buys:
        return quote
    if buys and not asks:
        return order
    return None


def to_document(doc: SheetDocument, dt: DocumentType) -> ExtractedDocument:
    """Fills the fields of the document type. What the type has no field for stays in the notes."""
    head, notes = {}, list(doc.notes)
    for f in dt.header_fields:
        fv = doc.header.get(f.name)
        if fv is None:
            head[f.name] = FieldValue()
            continue
        v = fv.value
        if f.type == "date":
            v = _date(v)
        elif f.type == "number":
            v = _number(v)
        elif f.type == "address":
            v = {"line1": _text(v)}
        else:
            v = _text(v)
        head[f.name] = fv.model_copy(update={"value": v, "confidence": 1.0 if v else 0.3})
    lines = []
    for i, ln in enumerate(doc.lines):
        out = {f.name: ln.get(f.name, FieldValue()) for f in dt.line_item_fields}
        if "line_number" in out and out["line_number"].value is not None:
            n = _number(out["line_number"].value)
            out["line_number"] = out["line_number"].model_copy(update={"value": int(n) if n is not None else i + 1})
        elif "line_number" in out:
            out["line_number"] = FieldValue(value=i + 1, confidence=1.0)
        lines.append(out)
    return ExtractedDocument(document_type=dt.name, header=head, lines=lines, notes="\n".join(notes))
