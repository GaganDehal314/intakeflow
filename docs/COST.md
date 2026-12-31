# What a document costs, and how to make it cost less

Measured on 25 December 2026 on 97 real business documents (340 pages) that the project had not made itself: television advertising
orders, contracts and invoices that US stations filed with the FCC, labeled by hand for Google's VRDU data set. They have
nested tables, lines running over page breaks, and scans, on 2 to 12 pages. How to repeat it: [eval/cost](../eval/cost/README.md).

**In short.** `agents.reading: economy` read documents of known forms for $0.101 instead of $0.221, 54% less, and got 4,843
of 4,844 values right. On documents of any form it saved 30% to 40%. Haiku alone, after Opus has sorted the pages, costs 84% less, but
one document in six then has a mistake.

## Known forms

57 documents, 218 pages. Three earlier documents of each of ten forms had been read before; seven documents are longer ones.
Cost includes $0.027 a file for Opus to sort the pages in every setup, for the reason given below. "Documents right" have no wrong and no missing value.

| Setup | Cost per document | Per page | Values right | Documents right |
|---|---|---|---|---|
| Opus 5.6 reads everything (the default setting, `full`) | $0.221 | $0.058 | 4844/4844 | 57/57 |
| Sonnet 5.6, same prompt | $0.132 | $0.035 | 4842/4844 | 56/57 |
| Haiku 5.5, same prompt | $0.036 | $0.009 | 4763/4844 | 48/57 |
| Opus 5.6 with the form's template, values only | $0.110 | $0.029 | 4836/4844 | 55/57 |
| Sonnet 5.6 with the form's template, values only | $0.070 | $0.018 | 4834/4844 | 55/57 |
| Haiku 5.5 with the form's template, values only | $0.030 | $0.008 | 4759/4844 | 45/57 |
| Hybrid: Haiku, checked by code; doubts to Opus | $0.126 | $0.033 | 4843/4844 | 56/57 |
| **Hybrid: doubts to Sonnet, and to Opus if the two differ (`economy`)** | **$0.101** | **$0.026** | **4843/4844** | **56/57** |
| Hybrid: doubts to a second Haiku reading, then Opus | $0.098 | $0.026 | 4843/4844 | 56/57 |
| Hybrid: doubts to a second Haiku reading, then Sonnet | $0.068 | $0.018 | 4841/4844 | 55/57 |

In the `economy` row, 32 documents were settled by Haiku and the checks, 12 by Sonnet agreeing, and 13 went to Opus.

## Documents of any form

40 documents, 122 pages, drawn at random after the first set of checks was fixed. 14 of them were of no known form, 26 were taken for one.

| Setup | Cost per document | Values right | Documents right |
|---|---|---|---|
| Opus 5.6 reads everything | $0.202 | 2935/2935 | 40/40 |
| Haiku 5.5, same prompt | $0.032 | 2911/2935 | 33/40 |
| `economy`, with the checks as they were fixed before | $0.122 | 2917/2935 | 37/40 |
| `economy`, with all checks of today | $0.142 | 2935/2935 | 40/40 |

The first `economy` row is the fair one. Three documents had a mistake: on one, both small models left out dates that stand in a
day grid, and on two an optional field was empty. Two checks came out of that: a missing required value is no longer settled by two models
agreeing, and a field that a form always had may not be empty. A third came from public contracts outside this set: an optional field may
not be empty if the page has a value at its label. The last row uses them on the same documents, so it shows that they work, not how they
do on others.

## Why Opus sorts the pages

Haiku sorts for $0.0008 a file instead of $0.027, and on these 57 files it did well. On the public contracts of
[eval/public](../eval/public/README.md) it did not: it split three long contracts into 3, 4 and 6 documents, left the later modification
out of a fourth, and took three bills of lading in one scan for one. All four contracts were then sent without the warning that a later modification changes
them. What sorting leaves out, no later check can see. So the recommended setting keeps `triage` on Opus.

## What brings the cost down

1. **A shorter answer.** The full reading reports confidence, page and evidence with every value. Asking for the values alone, and sending
   the text of a page instead of its picture where there is a text layer, takes Opus from $0.194 to $0.083 for the reading.
2. **A smaller model.** Haiku costs a fortieth of Opus per token. Its typical mistake is to add the time from the next column to a name.
3. **Knowing the form.** The template says where each value was on earlier documents and shows one line as it was read. It makes little
   difference to the values Haiku gets right. Its worth is in the checks: without a known form there is nothing to compare with.

## What the checks look at

The first reading is accepted only if nothing speaks against it:

- Haiku did not say it was unsure of a field that matters, and no required field is empty.
- Every number, date and name that matters is printed on the page, and within one column.
- Sums that always held on this form hold, and values are where the form usually has them.
- A small word classifier, trained in seconds on the documents read before, takes the same words for amounts, dates and codes. It
  runs on the server's processor and costs nothing per document. On ordinary forms it finds 84% to 99% of the values by itself, which is too little to read with and enough to notice
  a missed line or a rate taken for an amount.
- No optional field is empty while the page has a value at its label.
- The page carries no notice, such as DUPLICATE, CANCELLED or SUMMARY OF CHANGES, that the form did not carry before.

Simple forms need no model at all. On ten generated supplier forms, rules learned from three documents read 26 of 28 ordinary text
documents completely and declined the other two; they declined every document whose layout had been broken on purpose. The nested tables of
the advertising forms are beyond them. A PDF with ZUGFeRD or Factur-X data is read from that data, if it agrees with the page.

## Before you rely on it

- One wrong value in 4,844 passed all checks: a program name read from overlapping print.
- Most documents came from a handful of billing systems. A company with many senders that each write rarely will be closer to the second table.
- The full reading reports contradictions on a page as warnings. The small models remark on too much for that, so their remarks are shown to
  the reviewer but hold nothing. The rules of the configuration apply either way.
- Handwritten pages always get the full reading, so handwritten bills of lading save nothing.
- Run `intakeflow eval` with both settings on a company's own documents first. How much it saves depends on the kind of document, as the next section shows.
- Learning a form needs earlier documents read in full: about $0.17 each here, $5.03 for all ten forms. They have to be read anyway.

## Other kinds of documents

Three demo packs and the public sets of [ACCURACY.md](ACCURACY.md), 121 documents, read live with the recommended setting on 26 December 2026. No
form had been learned before, so this is the first day at a new company, not the hundredth.

| Set | Cost per document, `full` | `economy` | Difference | Settled by the small models |
|---|---|---|---|---|
| Supplier invoices, made up | $0.082 | $0.020 | -76% | 15 of 15 |
| Food, school and laboratory orders, real | $0.331 | $0.154 | -53% | 9 of 12 |
| Bills of lading, made up | $0.113 | $0.064 | -44% | 24 of 36 |
| German invoices, vendor samples | $0.270 | $0.163 | -40% | 1 of 2 |
| Food orders, made up | $0.102 | $0.067 | -34% | 8 of 16 |
| Long public invoices | $0.477 | $0.361 | -24% | 4 of 13 |
| US public contracts, up to 95 pages | $0.454 | $0.417 | -8% | 6 of 17 |
| Bills of lading, real scans | $0.127 | $0.169 | +32% | 0 of 8 |
| **All** | **$0.220** | **$0.157** | **-28%** | **67 of 119** |

All 9,749 checked values were right, and the same documents were held for a person as with the full reading. An earlier run had let four contracts
through that should have been held, because Haiku sorted the pages. The setting was corrected after that and run on the same documents, so this
shows that the faults are gone, not how it does on new ones.

The invoice and food order packs use `economy`. The other demo packs stay on `full`: long orders and contracts hardly gain, poor scans cost more, and
travel retail orders all went to the extractor anyway in the earlier run.

Prices in US dollars per million tokens, input and output, on 25 December 2026: Opus 5.6 $4 and $20, Sonnet 5.6 $2 and $10, Haiku 5.5 $0.10 and
$0.50. Costs are computed from token counts as one uncached request each. The Batch API halves them for documents that can wait.

## The form the small models are sent

These measurements were made through Claude Code. With an API key, Claude models up to version 5.5 accept at most 16 values that may
be null in one form, and an invoice has more. Haiku is then asked for the same fields with empty text for an absent value, and
numbers as text; code turns the answer back (`src/intakeflow/answer_form.py`). Text that is not a number is not guessed: the
full reading takes over. The accuracy of this form has not been measured on the sets above.
