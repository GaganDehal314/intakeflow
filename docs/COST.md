# What a document costs, and how to make it cost less

Measured on 25 December 2026 on 97 real business documents (340 pages) that the project had not made itself: television advertising
orders, contracts and invoices that US stations filed with the FCC, labeled by hand for Google's VRDU data set. They have
nested tables, lines running over page breaks, and scans, on 2 to 12 pages. How to repeat it: [eval/cost](../eval/cost/README.md).

**In short.** `agents.reading: economy` read documents of known forms for $0.065 instead of $0.221, 71% less, and got 4,843
of 4,844 values right. On documents of any form it cost about half as much as the full reading. The cheapest model alone costs 98%
less, but one document in five then has a mistake.

## Known forms

57 documents, 218 pages. Three earlier documents of each of ten forms had been read before; seven documents are longer ones.
Cost includes sorting the file. "Documents right" have no wrong and no missing value.

| Setup | Cost per document | Per page | Values right | Documents right |
|---|---|---|---|---|
| Opus 5.6 reads everything (the default setting, `full`) | $0.221 | $0.058 | 4844/4844 | 57/57 |
| Sonnet 5.6, same prompt | $0.106 | $0.028 | 4842/4844 | 56/57 |
| Haiku 5.5, same prompt | $0.010 | $0.003 | 4763/4844 | 48/57 |
| Opus 5.6 with the form's template, values only | $0.084 | $0.022 | 4836/4844 | 55/57 |
| Sonnet 5.6 with the form's template, values only | $0.044 | $0.012 | 4834/4844 | 55/57 |
| Haiku 5.5 with the form's template, values only | $0.004 | $0.001 | 4759/4844 | 45/57 |
| Hybrid: Haiku, checked by code; doubts to Opus | $0.099 | $0.026 | 4843/4844 | 56/57 |
| **Hybrid: doubts to Sonnet, and to Opus if the two differ (`economy`)** | **$0.065** | **$0.017** | **4843/4844** | **56/57** |
| Hybrid: doubts to a second Haiku reading, then Opus | $0.058 | $0.015 | 4842/4844 | 55/57 |
| Hybrid: doubts to a second Haiku reading, then Sonnet | $0.035 | $0.009 | 4840/4844 | 54/57 |

In the `economy` row, 32 documents were settled by Haiku and the checks, 15 by Sonnet agreeing, and 10 went to Opus.

## Documents of any form

40 documents, 122 pages, drawn at random after the checks were fixed. 14 of them were of no known form, 26 were taken for one.

| Setup | Cost per document | Values right | Documents right |
|---|---|---|---|
| Opus 5.6 reads everything | $0.202 | 2935/2935 | 40/40 |
| Haiku 5.5, same prompt | $0.008 | 2911/2935 | 33/40 |
| `economy`, with the checks as they were fixed before | $0.099 | 2917/2935 | 37/40 |
| `economy`, with two checks added afterwards | $0.109 | 2935/2935 | 40/40 |

The first `economy` row is the fair one. Three documents had a mistake: on one, both small models left out dates that stand in a
day grid, and on two an optional field was empty. Two checks came out of that. A missing required value is no longer settled by two models
agreeing, and a field that a form always had may not be empty. The last row uses them on the same documents, so it shows that
they work, not how they do on others.

## What brings the cost down

1. **A shorter answer.** The full reading reports confidence, page and evidence with every value. Asking for the values alone, and sending
   the text of a page instead of its picture where there is a text layer, takes Opus from $0.194 to $0.083 for the reading.
2. **A smaller model.** Haiku costs a fortieth of Opus per token. Its typical mistake is to add the time from the next column to a name.
3. **Knowing the form.** The template says where each value was on earlier documents and shows one line as it was read. It makes little
   difference to the values Haiku gets right. Its worth is in the checks: without a known form there is nothing to compare with.
4. **Sorting with Haiku** costs $0.0008 a file instead of $0.027, and chose the right document type every time. It split two of the 57 files
   where there was nothing to split; Opus split four.

## What the checks look at

The first reading is accepted only if nothing speaks against it:

- Haiku did not say it was unsure of a field that matters, and no required field is empty.
- Every number, date and name that matters is printed on the page, and within one column.
- Sums that always held on this form hold, and values are where the form usually has them.
- A small word classifier, trained in seconds on the documents read before, takes the same words for amounts, dates and codes. It
  runs on the server's processor and costs nothing per document. On ordinary forms it finds 84% to 99% of the values by itself, which is too little to read with and enough to notice
  a missed line or a rate taken for an amount.
- The page carries no notice, such as DUPLICATE or CANCELLED, that the form did not carry before.

Simple forms need no model at all. On ten generated supplier forms, rules learned from three documents read 26 of 28 ordinary text
documents completely and declined the other two; they declined every document whose layout had been broken on purpose. The nested tables of
the advertising forms are beyond them. A PDF with ZUGFeRD or Factur-X data is read from that data, if it agrees with the page.

## Before you rely on it

- One wrong value in 4,844 passed all checks: a program name read from overlapping print.
- Most documents came from a handful of billing systems. A company with many senders that each write rarely will be closer to the second table.
- The full reading reports contradictions on a page as warnings. The small models remark on too much for that, so their remarks are shown to
  the reviewer but hold nothing. The rules of the configuration apply either way.
- Handwritten pages always get the full reading, so handwritten bills of lading save nothing.
- It has not been measured on the other document packs. Run `intakeflow eval` with both settings on a company's own documents first.
- Learning a form needs earlier documents read in full: about $0.17 each here, $5.03 for all ten forms. They have to be read anyway.

Prices in US dollars per million tokens, input and output, on 25 December 2026: Opus 5.6 $4 and $20, Sonnet 5.6 $2 and $10, Haiku 5.5 $0.10 and
$0.50. Costs are computed from token counts as one uncached request each. The Batch API halves them for documents that can wait.
