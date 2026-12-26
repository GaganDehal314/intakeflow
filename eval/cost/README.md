# The cost benchmark

What does it cost to read a document, with which model, and is the result right? The findings are in
[docs/COST.md](../../docs/COST.md). This folder holds everything needed to check them.

```bash
pip install -e ".[dev,ml]"
python eval/cost/bench.py fetch     # downloads the public documents into eval/cost/vrdu (not part of this repository)
python eval/cost/bench.py score     # replays the kept answers: no model, no cost, a few minutes
```

`python eval/cost/bench.py -h` lists the steps that ask the models again.

## Documents

Television advertising orders, contracts and invoices that US stations had to file with the FCC, collected and labeled by hand
for Google's [VRDU](https://github.com/google-research-datasets/vrdu) data set ([paper](https://arxiv.org/abs/2211.15421)).
They are real business documents: nested tables, lines that run over page breaks, scans, and 2 to 12 pages each. The data set
carries no license file, so the documents are downloaded from its own repository and never stored here. `vrdu.json` names the files.

| Part | Documents | Used for |
|---|---|---|
| learn | 30 | Three of each of ten forms. Templates, rules and the word reader learn from what Opus read on them, not from the labels |
| test | 57 | Five more of each form, and seven of 8 to 12 pages. The benchmark |
| tune | 29 | Seen while the checks were written, never counted |
| fresh | 40 | Drawn at random, of whatever form, after the checks were fixed |

## Labels

The labels come from annotators who marked text found by an old OCR engine, and they have mistakes: a weekly row marked as the
dates of the line, a line cut by a page break marked twice, a lost decimal point. Each place where a model and a label differed
was looked up on the page. `corrections.json` lists what was changed, with the reason. The changes apply to every setup alike.
`marks.py` compares: numbers, dates and contract numbers must be equal; names may differ in spelling, because the labels do.
A name with the time from the next column added to it counts as wrong.

## Files

| File | Content |
|---|---|
| `bench.py` | Downloads, writes the requests, asks the models |
| `score.py` | Learns the forms, replays every setup, prints the table |
| `marks.py`, `corrections.json` | Comparison with the labels |
| `answers/` | Every answer with its token counts |
| `make_set.py` | Generates ten simple supplier forms, for the reading by rules |

Costs are computed from the token counts at list prices of 25 December 2026, as if each request had been one API call without
caching. The answers were made through Claude Code, which sends the same prompt and schema.
