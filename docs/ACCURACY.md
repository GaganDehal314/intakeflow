# Accuracy and cost, measured

Every figure here comes from running the whole product, from file to finished record, on labeled documents with
`claude-opus-5-5`, on 22 December 2026, except where a section names another model and day. Nothing was tuned after the labels were written, except where said.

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

## Five demos, made for this project

224 cases with 229 documents for the five buyer demos: 91 cases read on 25 and 26 December 2026, and 133 more on 26 December, made to look
like the mail of a busy week: photos, faxes, carbon copies, stamps, handwriting, mails and spreadsheets. `claude-opus-5-6` read them,
for food orders and invoices with the economy setting ([COST.md](COST.md)): two smaller models first, Opus where they differ.
The planted mistakes have to be stopped and everything else has to pass.

| Set | Cases right | Values right | Sent without a person | Silent errors | Model cost per document |
|---|---|---|---|---|---|
| Bills of lading | 58 of 58 | 3518/3518 | 41 of 63 | 0 | $0.080 |
| Long orders and change orders | 31 of 32 | 5811/5812 | 18 of 32 | 0 | $0.220 |
| Food orders in three languages | 44 of 46 | 2738/2752 | 31 of 46 | 2 | $0.094 |
| Travel retail orders | 43 of 43 | 2198/2198 | 24 of 43 | 0 | $0.106 |
| Invoices against order and receipt | 45 of 45 | 1700/1700 | 22 of 45 | 0 | $0.047 |

Costs include the discount for instructions repeated within the hour, as in a busy mailbox.

What was wrong:

- **Food orders:** two spreadsheets say `cases` and the reading says `case`, on 14 lines. Both orders were sent. The unit code for the ERP,
  the quantities and the prices were right, but the word is not what the sheet says, so it counts as a silent error.
- **Long orders:** `Fl 31` of a delivery address was read into the second address line on a spreadsheet that was held for another reason.
- **Travel retail:** three mails were first marked wrong because the expected values were: they asked for barcodes and line amounts that
  the mails do not contain. The labels were corrected and the readings are unchanged. Before that the set had 40 of 43 cases right.
- In the first run, three travel retail addresses were read correctly but not found, because the street was on the second
  address line. Matching looks at both lines since then.

### The bills of lading by rules alone

On the page Layouts the 63 bills are read a second time, by rules drawn from one bill per form and without a model. The recorded entries above are the measure.
All 63 land in the right one of 7 groups, and 1,977 of 2,133 values are right (92.7%) before anybody teaches anything. 118 of the others are reported as not read
and 38 are read wrong, mostly on photos and handwriting. By form: 334/351, 310/322, 275/320, 460/500, 279/288, 154/178 (filled in by hand), 165/174.
Eight corrections, each approved as a rule, bring it to 2,009.

Each form's own example is part of these figures. Text recognition is part of them too. With a form left out of the list, its bills are called new and are not
put in a wrong group. Whether real forms that come back month after month group as well has not been measured: the public documents contain none that repeat.

These documents are invented. Even the messy ones are tidier than real mail. That is what the public documents below are for.

## Long and difficult public documents

50 files with 810 pages that others published, read live by `claude-opus-5-6` on 25 December 2026. Sources, licences and
label rules: [eval/public](../eval/public/README.md). The last two sets carry no licence to pass them on, so they are not
in this repository. Reading only: the companies and items are in no sample table.

| Set | Files / pages | Values right, labels as first written | Values right, labels corrected | Sent though it should have been held | Cost per file |
|---|---|---|---|---|---|
| US public contracts and orders | 17 / 576 | 952/1023 | 999/1000 | 1 | $0.51 |
| Long invoices, five of them synthetic | 13 / 162 | 3375/3375 | 3375/3375 | 0 | $0.49 |
| Bills of lading | 6 / 8 | 206/207 | 206/207 | 0 | $0.11 |
| Spanish, Italian and Texas orders | 12 / 51 | 1941/2077 | 2068/2068 | 2 | $0.33 |
| German invoices, vendor samples | 2 / 13 | 153/153 | 153/153 | 0 | $0.27 |

What went wrong, and what changed:

- **A contract with a later modification in the same file** was sent with its first total, $23,200, not the amended
  $6,305,320. The orders set now reads the latest total and holds every such file. In a second live run all four files with a
  modification were held, no other was held for that reason, and all 1,017 values were right.
- **Two orders with a tax row** were sent although their lines add up to less than the total. A total check was missing in
  that configuration. On the same readings it now stops both.
- **Long lists.** A 140-line invoice used 49,813 of the 64,000 tokens then allowed for an answer. The limit is now 128,000. An
  order of 250 lines on 15 pages came out right (2514/2514 checks) with 111,000 tokens, in 11 minutes, for $2.48. Near 285
  lines a document of that kind fails with an error; it is never cut short in silence.
- **Label mistakes** were found by looking at the page for every miss. They are listed in the README of the set.

The second run came after changes made because of the first, on the same documents. It proves the fixes, not the accuracy on new ones.

**Repeated readings.** Two invoices read three times gave the same 1,559 values each time. On three poor scans 5 of 221
values differed: a blurred street number, marked as unsure, and the pieces of four rows that the instructions had left open.
The instructions now say how to count boxes on a shared skid. Read again after that, the bills of lading gave 214 of 214
values, eight labels for those rows included, at $0.13 a file.

**Cost follows lines more than pages:** a 95-page contract with 70 lines cost $1.92, a 49-page invoice with 140 lines $1.72.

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
