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

@@RESULTS@@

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
