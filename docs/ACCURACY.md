# Accuracy and cost, measured

Every figure here comes from running the whole product, from file to finished record, on labeled documents with
`claude-opus-5-5`, on 22 December 2026. Nothing was tuned after the labels were written, except where said.

**Read this first.** Most of these documents were generated for this project, and even the public ones are samples.
They show that the product works across layouts, scans and document types. They do not predict accuracy on a
particular company's documents: measure that with `intakeflow eval` on 30 to 100 of theirs before going live.

## Documents made for this project

28 files, 31 business documents and 3 that should be ignored. They include skewed, noisy scans, a rotated fax, a
handwritten form, several documents in one file, an Excel order, and planted mistakes the checks have to catch.

| Set | Checks passed | Values right | Sent without a person | Silent errors | Model cost per document |
|---|---|---|---|---|---|
| Purchase orders | 137/137 | 116/116 | 4 of 7 | 0 | $0.073 |
| Purchase orders: Excel, two in one PDF | 40/40 | 36/36 | 3 of 3 | 0 | $0.057 |
| Supplier invoices | 72/72 | 63/63 | 3 of 5 | 0 | $0.050 |
| Supplier order confirmations | 56/56 | 45/45 | 1 of 3 | 0 | $0.043 |
| Import entry packets | 135/135 | 110/110 | 5 of 8 | 0 | $0.052 |
| Insurance certificates | 68/68 | 57/57 | 1 of 3 | 0 | $0.067 |
| Freight invoices | 36/36 | 31/31 | 1 of 2 | 0 | $0.054 |
| **All** | **544/544** | **458/458** | **18 of 31** | **0** | |

Documents that waited for a person were meant to: the labels say which should be held. The first run on these sets read
every value correctly too, but let one invoice with a differing duty code through and raised two false alarms on
discounted lines. The rules and one faulty test document were fixed after that, and this is the run on the final code.

A *silent error* is a document sent without a person that had a wrong value. It is the number to watch.

## Public sample documents, not made by us

Ten sample documents that software vendors and public bodies publish, listed with links in
[eval/external](../eval/external/README.md). Labels were written before the first run and not changed.

| Set | Documents | Values right | Needed no edits | Silent errors | Model cost per document |
|---|---|---|---|---|---|
| Invoices | 5 | 118/118 | 5 of 5 | 0 | $0.097 |
| Purchase orders | 3 | 51/51 | 3 of 3 | 0 | $0.106 |
| Commercial invoice and packing list | 2 | 42/42 | 2 of 2 | 0 | $0.083 |
| **All** | **10** | **211/211** | **10 of 10** | **0** | **$0.097** |

All ten went to review, nine of them because their companies and items are not in the sample ERP data. So this measures reading, not
how many documents go through untouched. Only one of the ten is a scan.

## Cost

Costs are estimates: tokens counted during the run, at list prices of $4 per million input tokens and $20 per
million output tokens (cache reads $0.20). Hosting and review time are not included. A second reading
(`verify: always`) was not used; it roughly doubles the cost of a document.

## Repeat it

```bash
python eval/run_all.py --replay                      # the recorded answers of this run, no model needed
python eval/run_all.py --provider anthropic          # a new run with your key
```

The tests replay the recorded answers on every change, so a change that would alter any of these outcomes fails.
