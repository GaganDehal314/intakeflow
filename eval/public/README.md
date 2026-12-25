# Public documents

Documents other people published, used to measure accuracy and cost on something harder than our own samples. They are
counted separately from the made-up sets in `eval/packs`, and a result here is never added to a result there.

| Set | Documents | Pages | What it is | Nearest demo |
|---|---|---|---|---|
| `orders` | 17 | 576 | Orders and contract awards of US public bodies, 4 to 95 pages, up to 70 lines between forms and clauses. Two are degraded copies of two others | Long orders |
| `invoices` | 13 | 162 | Eight US supplier invoices (one with 37 lines) and five long customs invoices, 9 to 49 pages and up to 140 lines | Invoice matching |
| `bills_of_lading` | 6 | 8 | Bills of lading from US accident investigation files; one file is a poor scan of three papers of the same trailer | Bill of lading |
| `shop_orders` | kept outside | | Spanish, Italian and English orders for food, cleaning and laboratory goods. Configuration only | Food orders, travel retail |

```bash
python eval/public/fetch.py      # downloads the documents into eval/public/docs (not committed) and writes the labels
intakeflow eval -c eval/public/orders/config.yaml --cases eval/public/orders/cases.yaml --provider anthropic
intakeflow eval -c eval/public/invoices/config.yaml --cases eval/public/invoices/cases.yaml --provider anthropic
intakeflow eval -c src/intakeflow/templates/bill_of_lading/config.yaml --cases eval/public/bills_of_lading/cases.yaml --provider anthropic
```

## Sources

| Source | Used for | Licence |
|---|---|---|
| [ExtractBench](https://huggingface.co/datasets/llamaindex/ExtractBench) 1.2, LlamaIndex | `orders`, the eight supplier invoices | Apache 2.0 (data set) |
| [omni_extract_bench](https://huggingface.co/datasets/datalab-to/omni_extract_bench), Datalab | the five customs invoices. **These are synthetic**: long and awkward on purpose, not real trade | Apache 2.0 |
| [RealDoc-Bench](https://huggingface.co/datasets/Extend-AI/RealDoc-Bench), Extend | page images of the bills of lading, which come from public files of the US National Transportation Safety Board | Labels CC BY 4.0 (not used here). The rights in the pages are not established |

The documents belong to their publishers. Use them to test, not in anything handed to a client.

## Labels

- `orders` and `invoices`: the data sets' own answers, only brought to one format. The item lists of the customs invoices
  come from the text of the pages and are checked against the totals of the data set.
- `bills_of_lading`: written by hand from the pages before any model read them. What cannot be read with certainty has no label.
- Two customs invoices contradict themselves: the items of one add up to 2.00 less than its total, those of the other to about three
  times its total. The total check has to stop both, and the labels say so.
- When a run shows that a label is wrong, the correction goes into `fetch.py` with its reason, and the result is reported
  before and after. After the first run (25 December 2026): 23 rows of one contract carry no item number, which the script had
  turned into the word "None"; and the data set has no total for `gov_clin_schedule_0005`, where page 1 prints $48,870,000.00 and the modification on
  page 33 raises it to $49,364,708.61. The later one is the label.
- `modified` and the flag `later_modification` were added after the first run, from the pages of the four files concerned.
- The model's answers are not committed: they repeat text of documents that belong to others.
- Lines are paired by item number (`line_key`), so one missed line counts once and not for every line below it.
