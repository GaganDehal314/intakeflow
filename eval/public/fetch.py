"""Fetch the public documents of eval/public and write their labels as case files.

    python eval/public/fetch.py

The documents were published by others and are not in this repository. The labels come from the data sets named in
README.md, unchanged except for the format: dates as ISO dates, "$1,000.00" as 1000, and a blacked out value
("(b) (4)") or "NSP" (not separately priced) as empty. The two sets of answers written here by code are the line lists
of the long customs invoices, taken from the text of the pages and checked against the totals the data set gives.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent
CACHE = HERE / "docs"
HUB = "https://huggingface.co/datasets/{repo}/resolve/{rev}/{path}"
EXTRACT = ("llamaindex/ExtractBench", "v1.2")
OMNI = ("datalab-to/omni_extract_bench", "main")
REALDOC = ("Extend-AI/RealDoc-Bench", "main")

ORDERS = ["dd1155_schedule_continuation_0002", "dd1155_schedule_continuation_0007", "dd1155_schedule_continuation_0008", "dd1155_schedule_continuation_0011",
          "dd1155_schedule_continuation_0012", "gov_clin_schedule_0005", "gov_clin_schedule_0031", "gov_clin_schedule_0033", "gov_clin_schedule_0035",
          "gov_clin_schedule_0038", "sf1449_supplies_services_0003", "sf1449_supplies_services_0042", "sf1449_supplies_services_0059",
          "lancaster_county_ne_requisition_po_husker_steel", "lancaster_county_ne_requisition_po_husker_steel_corrupted",
          "texas_facilities_commission_purchase_order_shelton-keller", "texas_facilities_commission_purchase_order_shelton-keller_corrupted"]
INVOICES = ["stephenville-axon-invoice", "mission-tx-tyler-invoice", "southampton-ny-york-env-invoice", "aclu_cdwg_invoice", "fort_bend_operativeiq_invoice",
            "grafton_isotrope_invoice_19503", "hingham-grainger-invoice", "hingham-wbmason-invoice"]
BILLS = [38, 39, 40, 41, 42]
TRAILER = [55, 56, 64]  # three pages of one file: the papers of a single trailer
CUSTOMS = [f"2026-05-13T02-14-01__customs_invoice_22p__s{i}" for i in (1, 2, 3, 4, 5)]


# Corrections of the data set's answers, each checked on the page after the first run (README, "Labels").
CORRECTED = {"gov_clin_schedule_0005": {"header.total_amount": 49364708.61}}  # the last legible total, page 33; the data set has it empty
# These files hold the contract and later modifications of it (form SF 30 or its summary of changes).
MODIFIED = {"gov_clin_schedule_0005", "gov_clin_schedule_0031", "gov_clin_schedule_0033", "gov_clin_schedule_0035"}


def get(source: tuple[str, str], path: str) -> Path:
    out = CACHE / Path(path).name
    if not out.exists():
        out.parent.mkdir(exist_ok=True)
        url = HUB.format(repo=source[0], rev=source[1], path=urllib.parse.quote(path))
        with urllib.request.urlopen(url, timeout=300) as r:
            out.write_bytes(r.read())
    return out


def labels() -> dict[str, dict[str, Any]]:
    found = {}
    for split in ("short", "medium", "long"):
        with open(get(EXTRACT, f"{split}.jsonl"), encoding="utf-8") as f:
            for row in map(json.loads, f):
                found[row["id"].split("/", 1)[1]] = {**json.loads(row["expected_output"]), "_pdf": row["pdf"]}
    return found


def number(v: Any) -> float | None:
    if v is None or isinstance(v, (int, float)):
        return v
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", re.sub(r"\(b\)\s*(\(\d\))?", "", v))
    return float(m[0].replace(",", "")) if m else None


def iso(v: str | None) -> str | None:
    if not v:
        return None
    text = v.replace("-", " ").replace("/", " ").replace(".", "")
    text = re.sub(r"(?<=\d)(?=[A-Za-z])|(?<=[A-Za-z])(?=\d)", " ", text)
    for style in ("%Y %b %d", "%d %b %Y", "%Y %m %d", "%m %d %Y"):
        try:
            return datetime.strptime(" ".join(text.split()).title(), style).date().isoformat()
        except ValueError:
            pass
    raise ValueError(v)


def order(d: dict[str, Any]) -> dict[str, Any]:
    f = {"contract_number": d.get("contract_number") or d.get("contract_purchase_order_number"), "order_number": d.get("delivery_order_call_number") or d.get("po_number"),
         "solicitation_number": d.get("solicitation_number"), "requisition_number": d.get("requisition_number") or d.get("requisition_purchase_request_number"),
         "order_date": iso(d.get("date_of_order") or d.get("po_date") or d.get("effective_date") or d.get("award_effective_date") or d.get("issue_date")),
         "total_amount": number(d.get("total_award_amount", d.get("total_amount")))}
    asked = {"contract_number": ("contract_number", "contract_purchase_order_number"), "order_number": ("delivery_order_call_number", "po_number"), "solicitation_number": ("solicitation_number",),
             "requisition_number": ("requisition_number", "requisition_purchase_request_number")}
    f = {k: v for k, v in f.items() if k not in asked or any(a in d for a in asked[k])}  # only what the data set has an answer for
    rows = d.get("line_items") or d.get("clin_line_items") or d.get("clin_items") or []
    lines = [{"item_no": r.get("item_number") or r.get("item_no") or r.get("line_no"), "quantity": number(r.get("quantity_ordered", r.get("quantity"))), "unit": r.get("unit", r.get("unit_of_measure")),
              "unit_price": number(r.get("unit_price")), "amount": number(r.get("amount", r.get("extended_price")))} for r in rows]
    # A row without a printed number has no label for it and is paired by position.
    lines = [{**r, "item_no": str(r["item_no"])} if r["item_no"] else {k: v for k, v in r.items() if k != "item_no"} for r in lines]
    return {"fields": {f"header.{k}": v for k, v in f.items()}, "line_key": "item_no", "lines": lines}


def invoice(d: dict[str, Any]) -> dict[str, Any]:
    f = {"invoice_number": d["invoice_number"], "invoice_date": d["date"], "supplier_name": d["vendor"]["name"], "supplier_vat_id": d["vendor"]["tax_id"], "po_number": d["purchase_order_number"],
         "currency": d["currency"], "net_total": d["subtotal"], "total_due": d["total_amount"]}
    return {"fields": {f"header.{k}": v for k, v in f.items()},
            "lines": [{"item_number": r["item_code"], "quantity": r["quantity"], "unit_price": r["unit_price"], "amount": r["amount"]} for r in d["line_items"]]}


def customs(pdf: Path, gold: dict[str, Any]) -> dict[str, Any]:
    import pypdfium2

    doc = pypdfium2.PdfDocument(pdf)
    text = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    text = text.replace("\r", "").replace("\u202f", " ").replace("\xa0", " ")
    dot = lambda s: float(re.sub(r"[ ,](?=\d{3}(\D|$))", "", s).replace(",", "."))  # noqa: E731
    kilos = lambda s: float(s.replace(" ", "").replace(",", "."))  # noqa: E731
    money, lines = r"(?:\d{1,3}(?:[ ,]\d{3})+|\d+)[.,]\d{2}", []
    if "Mat No:" in text:
        row = rf"^(?P<head>[\d./ ]*\d) (?P<qty>\d+) (?:(?!Mat No:).*\n)?Mat No: (?P<item>\S+)\n(?P<body>(?:(?!Mat No:).*\n)*?)(?P<price>{money}) (?P<total>{money})$"
        for m in re.finditer(row, text, re.M):
            lines.append((m, re.search(r"HS Code: (\S+)", m["body"])[1], re.search(r"Country of origin: (.+)", m["body"])[1], re.search(r"Net weight: ([\d ,.]+) kg", m["body"])[1]))
    else:
        row = rf"^\d+ (?P<item>[A-Z]+-?\d+-\d+|[A-Z]{{2}}-\d+) (?P<body>(?:.*\n)+?)(?P<qty>\d+) [a-z]+\.? (?P<price>{money}) (?P<total>{money})(?: (?P<kg>\d+,\d+))?$"
        for m in re.finditer(row, text, re.M):
            lines.append((m, re.search(r"HS Code: (\S+)", m["body"])[1], re.search(r"Country of origin: (.+)", m["body"])[1], m["kg"]))
    out = []
    for m, hs, origin, kg in lines:
        r = {"item_number": m["item"], "quantity": int(m["qty"]), "unit_price": dot(m["price"]), "amount": dot(m["total"]), "hs_code": hs, "origin": origin.strip()}
        out.append(r | ({"net_weight_kg": kilos(kg)} if kg else {}))
    printed = text.count("HS Code:") if "Mat No:" in text else len(re.findall(r"^HS Code:", text, re.M))
    print(f"  {pdf.name}: {len(out)} of {printed} lines, sum {sum(r['amount'] for r in out):.2f}, data set says {gold.get('total_customs_value')} and {gold.get('line_item_count')} lines")
    if len(out) != printed:
        raise SystemExit("the line list could not be read from the text")
    printed_total = re.search(rf"Total value for customs purposes EUR ({money})", text)
    f = {"invoice_number": gold["invoice_number"], "supplier_name": gold.get("exporter_name") or (gold.get("exporter") or {}).get("name"), "currency": gold.get("currency"), "net_total": gold.get("total_customs_value") or (dot(printed_total[1]) if printed_total else None)}
    adds_up = abs(sum(r["amount"] for r in out) - (f["net_total"] or 0)) < 0.01  # two of the five do not: the check has to say so
    return {"fields": {f"header.{k}": v for k, v in f.items() if v is not None}, "line_key": "item_number", "lines": out,
            "flags_exclude" if adds_up else "flags_include": ["net_total_wrong"]}


def bills() -> list[Path]:
    """The labels of these are written by hand in bills_of_lading/cases.yaml."""
    from pypdf import PdfWriter

    pages = [get(REALDOC, f"docs/supply_chain_{n}.pdf") for n in TRAILER]
    stack = PdfWriter()
    for page in pages:
        stack.append(page)
    stack.write(CACHE / "trailer_stack.pdf")
    return [get(REALDOC, f"docs/supply_chain_{n}.pdf") for n in BILLS] + [CACHE / "trailer_stack.pdf"]


def write(name: str, cases: list[dict[str, Any]]) -> None:
    class Plain(yaml.SafeDumper):
        def ignore_aliases(self, data: Any) -> bool:
            return True

    head = "# Written by eval/public/fetch.py. Sources and licences: eval/public/README.md\n"
    (HERE / name / "cases.yaml").write_text(head + yaml.dump({"cases": cases}, Dumper=Plain, sort_keys=False, width=200, allow_unicode=True, default_flow_style=None), encoding="utf-8")


def main() -> None:
    known, sums = labels(), {}

    def case(name: str, pdf: Path, expect: dict[str, Any]) -> dict[str, Any]:
        sums[pdf.name] = hashlib.sha256(pdf.read_bytes()).hexdigest()
        return {"id": name, "file": f"../docs/{pdf.name}", "expect": expect}

    orders = []
    for n in ORDERS:
        expect = order(known[n])
        expect["fields"] |= {**CORRECTED.get(n, {}), "header.modified": n in MODIFIED}
        expect["flags_include" if n in MODIFIED else "flags_exclude"] = ["later_modification"]
        orders.append(case(n, get(EXTRACT, known[n]["_pdf"]), expect))
    write("orders", orders)
    cases = [case(n, get(EXTRACT, known[n]["_pdf"]), invoice(known[n])) for n in INVOICES]
    for n in CUSTOMS:
        pdf, gold = get(OMNI, f"pdfs/{n}.pdf"), json.loads(get(OMNI, f"gold/{n}.json").read_text())
        cases.append(case(n.split("__", 1)[1], pdf, customs(pdf, gold)))
    write("invoices", cases)
    for pdf in bills():
        case(pdf.stem, pdf, {})
    listed = HERE / "SHA256SUMS"
    if listed.exists():
        old = dict(reversed(x.split("  ")) for x in listed.read_text().splitlines())
        for name, digest in sums.items():
            if old.get(name, digest) != digest:
                raise SystemExit(f"{name} is not the file the labels were written for")
    listed.write_text("".join(f"{v}  {k}\n" for k, v in sorted(sums.items())))


if __name__ == "__main__":
    main()
