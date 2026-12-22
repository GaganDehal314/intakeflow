# Changelog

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
