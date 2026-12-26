# Parts matching

For distributors of industrial parts. Customers send requests and orders in their own words, as PDFs, scans,
spreadsheets and emails. This workflow finds the item each line means in the company's own records, works out quantity,
price and warehouse stock, and produces a draft quote, a sales order or a cost update. What it is not sure of goes to a
person, with the reason and the question to ask the customer.

It is a separate folder with its own environment, built on [IntakeFlow](../README.md): intake, reading, rules, review
screens, audit trail and ERP delivery come from there. What is new here is everything about parts.

```bash
cd parts_matching
uv sync --extra dev                 # or: python -m venv .venv && .venv/bin/pip install -e .. -e ".[dev]"
.venv/bin/partsmatch demo           # made-up distributor, 3,497 items, 11 documents; no key needed
```

Then open http://127.0.0.1:8090/parts.

## How a line is matched

| Step | What happens |
|---|---|
| 1. Read | Code reads PDFs with text in them and spreadsheets where it can; the model reads the rest. The text of each line is kept exactly as printed. Numbers have to be found on the page; scans are read twice |
| 2. Numbers | Our number, the customer's own number, the maker's, a competitor's or an old one. A number that contradicts the description beside it goes to a person |
| 3. Facts | The description is turned into facts by the sheet for its part family: `SHCS 1/4-20X3/4 18-8` is a socket head cap screw, 1/4-20, 3/4 inch, 18-8 stainless |
| 4. Compare | **One fact that disagrees rules an item out, however similar the wording is.** Nothing may be missing and no word may be left over |
| 5. Decide | Everything agrees: matched. One likely item: a person confirms. Several fit: the question that tells them apart. None fits: it says so and shows the nearest |
| 6. Result | Pieces from boxes and hundreds, the customer's price, margin, which warehouse and bin, back orders |

A model is asked only to choose among items that already fit. It cannot overrule a fact, and a person confirms its choice.

This is deliberately not a similarity score. A grade 2 bolt and a grade 5 bolt are 96% alike as text and are not the
same bolt.

## Instructions by part family, and feedback

Each of the 14 part families has its own sheet: what decides the item, how the trade abbreviates it, what silence means,
what to ask. When a match did not go as needed, the reviewer picks the right item and writes an instruction in a plain
sentence. It is tried on every match confirmed so far before it can be switched on. See [docs/FAMILIES.md](docs/FAMILIES.md).

## What was measured

The records are those of a made-up distributor; all figures are from 26 December 2026. No client data has been used.

**Request lines nobody here worded.** Two models wrote lines from plain facts, imitating eight kinds of people (a
mechanic on a phone, an old ERP system, a careful engineer ...). They never saw the matcher or its word lists.

| Set | Lines | Wrong item without a person | Complete lines matched without a person |
|---|---|---|---|
| Held-out, scored once before anything was learned from it | 600 | 0 | 375 of 479 (78%) |
| Fresh, written after the last change and scored once | 400 | 0 | 264 of 319 (83%) |
| The fresh lines with IntakeFlow's general word matcher, as it was | 400 | 5 | 38 of 319 (12%) |

The other complete lines went to a person, nearly always with the right item on the list. Lines with something left out
on purpose were asked about; the exception is a bearing without a clearance, which the standard defines as normal.
Items the company does not keep were never replaced by a similar one.

**A real catalog.** 36,170 items of an industrial supplier, published under CC BY 4.0, 2,897 of them in one of the
families. It comes without real requests, so items were asked for by their own data: 11,076 requests, 0 wrong. By maker and
number 91% were found without a person. By words alone almost all went to a person, because most of that catalog lies outside
the 14 families. Six wrong matches in an early try ("100mL" taken for a part number) led to a fix before this count.

**Reviewers' instructions.** 16 sentences, clear and unclear ones: 16 did what the reviewer meant, including one that has
to be turned down for being vague.

**Full documents.** Eleven invented documents with 324 lines, read live by Claude Opus 5.6: a request as PDF, a scan, a
138-line inquiry, an Excel list, a plain email, three orders, two supplier quotes, and a notice that is no request.

| | |
|---|---|
| Values read correctly | 917 of 917, and all 72 supplier costs worked out from prices per 100 and per 1,000 |
| Lines matched without a person | 261 of 324 (81%), all to the right item |
| Lines for a person | 63, among them all 29 that were incomplete or not kept on purpose; 3 were wrongly said not to be in the records |
| Planted faults caught | 2 of 2 |
| Model cost at API prices | $2.47 for all: $0.13 to $0.23 for a usual document, $1.30 for 138 lines, nothing to $0.03 for Excel |

The three missed lines and one needless question led to small fixes after these counts; `eval/documents.py replay` shows today's result. The
descriptions come from the blind sets, so this measures reading and the whole chain more than matching.

## Limits

- **Not tested on a client's records or documents.** The match rate depends on how the descriptions in the records are
  written. `partsmatch check` shows that in a minute; run old requests with a known outcome before promising anything.
- Fourteen families cover fasteners, power transmission, pipe fittings and seals. Other products are matched by number, or by
  words with a person confirming, until they get a family file.
- Drawings and photos of parts are not matched, and WhatsApp is not an inbox.
- SAP, Business Central and NetSuite were tested against simulated answers, not real systems.
- English only. Metric and inch sizes are both read.

## Documentation and tests

[docs/SETUP.md](docs/SETUP.md) set up a company · [docs/DATA.md](docs/DATA.md) the records it needs ·
[docs/FAMILIES.md](docs/FAMILIES.md) family sheets and instructions

```bash
.venv/bin/pytest -q -n auto                    # unit, workflow, ERP and page tests, without a model
.venv/bin/python eval/documents.py replay      # the 11 documents against their labels, from recorded readings
.venv/bin/python eval/blind.py score fresh     # the blind lines
.venv/bin/python eval/instructions.py score    # reviewers' sentences: understood as meant?
.venv/bin/python eval/public_catalog.py        # a public catalog; its docstring says where to get it
```
