# Changelog

## Unreleased

- **New look:** beige pages, a gray rail and dull copper for what can be pressed. The rail holds the clients and the pages of the open one, in place of the menu on top, so documents get the whole height. One light appearance on every computer.
- **Tabs in a sidebar, one per client.** Each has its own documents, instructions, checks, layouts and dashboard, made from a template in the browser, with `intakeflow tab`, or with `./hosting.sh tab`. Sign-in and the daily limit are shared.
- **Layouts**, a new page: documents are grouped by their printed form, never by who sent them. Rules drawn from one checked document per form read the rest without a model. A correction becomes a rule for one form or for all of them, is tried on every document with known values first, and cannot be approved if it would make a value wrong. Mistakes on the paper stay as printed and go to the sender or a person. `intakeflow layouts` writes the same board as one web page. The page works beside the pipeline: it changes no reading and sends nothing.
- `intakeflow discover` and `intakeflow extract` start again. Both stopped with an error before reading anything. The request sent with an API key is now covered by a test.
- **Instructions in the browser.** Up to five Markdown files, starting with `company-context.md` and `field-rules.md`, written on the new page **Instructions**. Every document is read with the newest version. Headings that name a field are recognised and shown. Every version is kept.
- **Feedback on a document.** Say in your own words what is wrong; the document is read again and each point is answered, with a list of the values that changed. Values typed by hand stay. An administrator can keep a point as a rule for all documents.
- The menu is now **Add documents**, **Instructions**, **Approve**, **Dashboard**, **Settings**. *Learned matches* shows where there are ERP lists to match with.
- `review.approve_every_document`: nothing is sent without a person. `agents.daily_limit_usd`: reading pauses for the day at an estimated amount.
- `auth.oidc.allowed_emails` limits single sign-on to named people. With Google as the provider, a configuration that would let in anybody is refused.
- Template `starter`: orders and invoices without any ERP lists, approved documents as Excel files.
- `deploy/gcp`: hosting on one small Google Cloud machine behind a Cloudflare Tunnel, with one script. The image can be built without the large optional parts (`--build-arg EXTRAS=`). Without a domain, a small Worker gives it a free address (`deploy/gcp/address`). `./hosting.sh selftest` tries the whole way of a document on the server, in a copy beside the real site.
- The economy setting works with an API key. Claude models up to 5.5, among them the small one, refuse a form with more than 16 values that may be null, so every document went to the large model at full price. They are now asked for the same form without null, and the answer is turned back. The measurements were made through Claude Code, which has no such limit.
- *Sent without a person* on the dashboard no longer counts documents a person approved unchanged.
- `intakeflow check` names a mistake in the configuration in one line instead of a traceback.
- With written instructions, the economy setting no longer lets code alone read a document (embedded invoice data, rules learned per form), because code cannot follow them.
- Demo pages and dashboards lead with what is proven. They state the results and that the documents are samples, and leave the history of the tests to `docs/ACCURACY.md`. In `showcase.yaml`, `strength` replaces `misses`.
- `parts_matching/`: a separate workflow for distributors of industrial parts. Requests, orders and supplier quotes are matched to the item records by the characteristics of each part, with stock, prices, a review page and reviewers' instructions. See its README.
- Goods are no longer accepted on similar wording alone when a number differs: grade 2 used to pass for grade 5. Such lines now go to the model or a person.
- `apply_presets` takes files that lie beside the company's own configuration.
- `agents.reading: economy` reads a document by the cheapest means that code can confirm: embedded ZUGFeRD or Factur-X data, rules learned per form, a small model, and the extractor only when needed. Off by default, on in the invoice matching and food order packs. Measurements and the benchmark are in `docs/COST.md` and `eval/cost`.
- Five more packs with sample documents: bills of lading, long orders with option codes and change orders, food orders in three languages, travel retail orders, and supplier invoices against order and goods receipt.
- `intakeflow showcase` builds one web page to show a buyer from a pack's recorded readings: a guided walk from a messy document over the question and the finished entry to the buyer's own numbers and a trial. Every answer is carried out in the product.
- 133 more sample documents for the five demo packs: photos, faxes, carbon copies, handwriting, mails and spreadsheets.
- Values are marked on scans, photos and handwriting too, in the review screen and the demo page, with text recognition that runs locally (extra `ocr`).
- `src/intakeflow/artifacts/`: a place for downloaded pages, reports and workbooks. Its content is never committed or packaged.
- `intakeflow dashboard` builds the operations view of the same pack: every document, the reasons it waited, amounts in question, a chart of the pack's own, and a savings estimate.
- Presets for sales orders in SAP S/4HANA and Business Central, tested against simulated answers. REST connections can fetch an SAP session token (`csrf`) and look for an existing order before sending (`find`).
- Rules: `values` for messages, `check_digit()` for barcodes and tax numbers. Matching: `when` on a strategy.
- Addresses match when the street is on the second line.
- `eval`: `line_key` pairs long line lists by a field. Sets of public documents in `eval/public`, with results in docs/ACCURACY.md.
- Answers may be up to 128,000 tokens long, twice as before.

## 1.0.0

First complete release.

**Documents.** Packs for purchase orders, supplier invoices, supplier order confirmations, import entry packets, insurance certificates and freight invoices. Several documents in one file are split. Excel, Word and CSV files are read as well as PDFs and page images. Documents that arrive together are checked against each other.

**Review.** New screen with the values highlighted on the page, a record picker, a dashboard and settings. Matches can be remembered and removed again.

**ERP.** NetSuite and QuickBooks Online: read reference data, create records, and show the number that comes back. A generic REST connection for middleware. Presets for each. Failed deliveries are retried without creating a second record.

**Running it.** Accounts with three roles, single sign-on, API keys. Uploads are queued and survive a restart. Postgres as an alternative to SQLite. Originals and data are deleted on schedule.

**Quality.** Optional second reading. Model answers can be recorded and replayed, which drives the offline demo and the regression tests.

### Changes to existing installs

- `INTAKEFLOW_UI_USER` and `INTAKEFLOW_UI_PASSWORD` are gone. Set `INTAKEFLOW_ADMIN_EMAIL` and `INTAKEFLOW_ADMIN_PASSWORD`, or use the setup code in the log.
- `POST /api/upload` takes `files` (repeatable) and answers 202 with an `upload_id`. `GET /api/jobs` answers `{items, total, counts, processing}`.
- `agents.provider: replay` was replaced by `intakeflow eval --replay FILE`.
- Rule expressions are limited to a safe subset of Python.

### Security

- Fixed: text from a document was placed in the old review page as HTML, so a crafted document could run a script in the reviewer's browser.

## 0.1.0

Classification, triage, extraction, matching, validation and CSV export for purchase orders and invoices.
