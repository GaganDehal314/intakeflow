# Downloaded artifacts

Copies of the pages, documents and workbooks made for IntakeFlow, so they can be opened without a connection.
Everything here except this file and `.gitignore` stays on your computer: git ignores it, and it is not part of the package.
The repository is public, and some of these files name companies, prices and margins.

| Folder | What is in it | May a client see it? |
|---|---|---|
| `client-demos/` | One guided demo per kind of document. Open the file in a browser and go through its five steps. | Yes. All documents in it are invented. |
| `dashboards/` | What the person who runs the desk would see every morning. | Yes, if they ask what daily use looks like. |
| `decision-pages/` | One page per company for the person who decides: the work today, the work after, and what both cost. PDF to send, Word in `word/` to edit. | Yes, each to its own company, before the deck, after you have added the date and your contact line. |
| `pitch-decks/` | A ten-slide deck for each of the top ten companies, as PDF. | Yes, each to its own company, after your name and contact line are on the last slide. |
| `internal/` | Market reports, company lists, outreach plan, costs, case studies with your margin. | No. |

Rebuild the demos and the dashboards from the code (they are written to the current folder):

```bash
pip install -e ".[ocr]"          # finds the values on scans and photos
intakeflow showcase --pack bill_of_lading
intakeflow dashboard --pack bill_of_lading
```

The packs are `bill_of_lading`, `long_orders`, `food_orders`, `travel_retail_orders` and `invoice_matching`.
