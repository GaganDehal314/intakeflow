# Architecture

IntakeFlow is a pipeline of specialised agents, each with one job and a typed
input/output contract, coordinated by plain code (`orchestrator.py`). The model is used
where judgement is needed (reading documents, choosing between plausible ERP records);
everything that can be deterministic is (matching scores, business rules, CSV output).
That keeps behaviour explainable to clients, cheap per document, and testable.

```
                   ┌──────────────────────── Connectors ─────────────────────────┐
  Outlook / M365 ─►│ msgraph   front   imap   folder (scan/fax/SFTP drop, .eml)  │
                   └───────────────┬─────────────────────────────────────────────┘
                                   │ InboundMessage (sender, subject, body, attachments)
                                   ▼
                        stored, queued, dedupe by file SHA-256
                                   │
                ┌──────────────────▼──────────────────┐
                │ 1. ClassifierAgent  (Claude, low)    │  which attachments are POs / invoices / neither
                └──────────────────┬──────────────────┘
                     normalize: images, TIFF faxes, Excel, Word, CSV → PDF
                ┌──────────────────▼──────────────────┐
                │ 2. TriageAgent      (Claude, low)    │  only for scans / several pages: page roles,
                │    cover sheet · T&C · blank · PO    │  rotation, and where each document starts
                └──────────────────┬──────────────────┘
                ┌──────────────────▼──────────────────┐
                │ 3. ExtractionAgent  (Claude, high)   │  schema generated from tenant fields;
                │    value + confidence + evidence     │  structured outputs; optional 2nd reading
                └──────────────────┬──────────────────┘
                ┌──────────────────▼──────────────────┐
                │ 4. MatchingAgent                     │  deterministic scoring vs ERP tables,
                │    learned matches, header, lines    │  one batched Claude tie-break per level
                │    + enrichment (prices, UOMs)       │  for ambiguous cases only
                └──────────────────┬──────────────────┘
                ┌──────────────────▼──────────────────┐
                │ 5. ValidationAgent  (no model)       │  required fields, confidence policy,
                │                                      │  price / qty / totals / dates / dupes
                └──────────────────┬──────────────────┘
                     review policy: errors → hold, warnings → export with flags (configurable)
                      │                                   │
          ┌───────────▼──────────┐            ┌───────────▼────────────┐
          │ Review UI (reps fix, │──approve──►│ 6. ExportAgent         │ file → folder / SFTP / webhook,
          │ matching re-runs)    │            │    + read-back         │ or record → NetSuite / QuickBooks / REST
          └──────────────────────┘            └────────────────────────┘
                                   connector.mark(processed | review | ignored | failed)
```

## Components

| Path | Responsibility |
|---|---|
| `config.py` | Tenant config schema (pydantic). The whole customisation surface. `${ENV}` expansion for secrets |
| `connectors/` | `fetch()` new messages without marking them; `mark()` the outcome (move folder / tag / mark read). Microsoft Graph, Front, IMAP, folder |
| `pdf.py` | Image/TIFF → PDF, text-layer detection, page rendering, page subsetting and rotation |
| `llm.py` | The only place that calls Claude. Structured outputs, streaming, prompt caching of the stable tenant instructions, refusal fallback, usage and cost accounting |
| `recordings.py` | Records real answers and replays them: the demo and the regression tests |
| `erp.py` | NetSuite, QuickBooks and REST clients; the record templates |
| `agents/verifier.py` | Optional second, independent reading; disagreements are flagged |
| `agents/classifier.py` | Email + attachment triage |
| `agents/triage.py` | Page roles and rotation for scans, faxes and multi-page files |
| `agents/extraction.py` | Builds the JSON schema and prompt from field definitions; returns values with confidence, page and evidence |
| `agents/reader.py` | Economy reading: the cheapest reader that code can vouch for, and the checks that decide it |
| `words.py`, `layouts.py`, `tagger.py`, `einvoice.py` | Words with their places; rules learned per form; a small trained word reader; embedded invoice data |
| `reference.py` | Loads reference tables (CSV, XLSX, SQL, HTTP); scoring functions; matcher and enrichment engine |
| `agents/matching.py` | Runs matchers, batches ambiguous cases into one model call, applies results, raises match flags |
| `agents/validation.py` | Built-in checks and declarative rules |
| `agents/export.py` | Renders the import file from the column mapping; delivers atomically |
| `agents/discovery.py` | Onboarding: proposes a tenant config from sample PDFs + the ERP import template |
| `orchestrator.py` | Runs the pipeline, applies the review policy, review actions (edit, approve, reject, retry) |
| `store.py` | SQLite or Postgres: documents, upload queue, originals, audit events, learned matches, accounts |
| `tabs.py`, `ui/side.js` | Tabs, one per client: a folder, pipeline and app for each, reached at `/tab/<id>/`; the sidebar |
| `api.py`, `auth.py` | REST API; accounts, single sign-on, roles, API keys |
| `ui/` | The review screen: a static page that uses only the API |
| `clusters.py`, `zones.py`, `board.py` | The page Layouts: documents in groups by their form; the rule reader and learner; state, rights and the data of the page |
| `ui/zones.js`, `ui/layouts.js` | The same reader in the browser, so that a rule is tried on every document before it is approved |
| `scan_words.py` | Finds read values on scans and photos with local text recognition |
| `showcase.py`, `dashboard.py` | The two pages for a buyer, from a pack's recorded readings |
| `instructions.py` | The company's Markdown files: versions, recognised headings, how they are put before the model |
| `highlights.py`, `stats.py` | Where values sit on the page; dashboard figures |
| `presets/` | Ready-made ERP connections and record templates |
| `cli.py` | `init`, `discover`, `check`, `process`, `run`, `serve`, `demo`, `eval`, `showcase`, `dashboard`, `layouts`, `preset`, `tab`, `test-connections`, `user`, `cleanup`, `jobs` |

## Why this split (multi-agent, code-orchestrated)

- **Separation of concerns keeps each prompt small and specific.** The classifier never
  sees field definitions; the extractor never sees ERP tables; the matcher sees only a
  shortlist of candidate rows, never the full customer or item master.
- **Model cost scales with difficulty.** A clean one-page PO costs two calls (classify,
  extract). Triage only runs for scans/faxes/multi-page files; the matching tie-break
  only runs when deterministic matching is unsure, and batches all such cases into one call.
- **Every decision is explainable.** Matches carry their strategy, score and candidates;
  flags carry the rule id, field path and values; the audit log records every action.
- **Customisation never touches code.** New fields, matchers, rules and output columns
  are config. For the rare thing YAML cannot express, plugins hook in at
  `after_extraction`, `after_validation`, and `before_export`.

## Model usage

| Agent | Default effort | Notes |
|---|---|---|
| Classifier | low | Text snippets; first-page image only when there is no text layer |
| Triage | low | Low-resolution page thumbnails |
| Extraction | high | Full cleaned PDF (text + page images) and covering email; streaming with large `max_tokens` for long POs |
| Matching tie-break | medium | Only ambiguous cases, batched |

With `agents.reading: economy`, Claude Haiku reads first, Claude Sonnet settles doubts, and the extractor reads what is left: see
[COST.md](COST.md).

All agents default to `claude-opus-5-5`; each agent's model and effort are configurable
per tenant (`agents:`), e.g. to trade cost for accuracy on high-volume clean documents.
The model provider can be the Claude API, Amazon Bedrock or Google Vertex AI so inference
can run inside a client's own cloud account. Refusal fallback is enabled on the Claude API.

Stable per-tenant instructions (system prompt with field definitions) are marked for
prompt caching, so repeated documents for the same tenant reuse that prefix.

## Data handling

- Originals are stored by SHA-256 under `data/files/`. They are deleted after `storage.keep_documents_days`,
  values and history after `storage.keep_data_days`. Documents still waiting for a person are kept.
- A list of exported document numbers outlives both, so a duplicate is still caught.
- Documents, history, accounts and the queue live in SQLite (`data/jobs.db`) or Postgres
  (`storage.database_url`). With Postgres several servers can share one queue; originals then need shared storage.
- No document content is sent anywhere except the configured model provider and the
  configured destinations.

## Delivery without duplicates

Before a document is sent, its number is claimed in the store, so two copies released at the same moment cannot
both go out. Every record carries an idempotency key made from the document id: NetSuite gets it as `externalId`
(the record is created or updated in place), QuickBooks as `requestid`, REST as an `Idempotency-Key` header.
Outages are retried with growing pauses; an answer such as "invalid field value" is not retried but shown to the
reviewer. When one of several destinations fails, only that one is tried again. After a record exists in the ERP,
IntakeFlow's copy is locked.

## Instructions and feedback

Two ways for people to steer the reading, both in plain words and neither with training.

*Instructions* are versioned rows. The newest version of every file is added to the system prompt of the extractor, the economy reader and the second
reading; the classifier and triage get the company context only. The document records which versions it was read with, so documents read with older ones can be found and read again.

*Feedback* belongs to one document. Its points travel with a new reading, which must answer each one. What changed is computed by code from the two
readings, not reported by the model. The earlier reading stays until the new one is complete, values typed by a person are put back, and matching and checks run
again. Such a document always goes back to a person. A point holds for other documents only when an administrator keeps it as a rule.

Instructions come from signed-in administrators. Text inside a document is never treated as an instruction.

## Layouts: reading by rules

The page Layouts works on documents that the pipeline has read. It uses no model, changes no entry and sends nothing.

*Grouping* (`clusters.py`) compares the printed words of a page and where they stand. Party names and addresses are masked, numbers are left out, and the page
is laid over the form with the best shift, scale and turn, so photos and crooked scans fit as well. A page belongs to a form when at least half of the form's
words are in place and no other form comes close; otherwise it is unclear or new. An unclear page is never read by rules until a person places it.

*Rules* (`zones.py`) say where a value stands on one form: after or below a printed label, at a fixed place, in a table column, or beside a marked box. They are
drawn from one document per form, whose entry is known. Taught rules lie on top: a phrase that settles a field, the meaning of an empty place, an abbreviation.
The rules of a form win over the rules for all forms. Something printed that a rule cannot read is reported as not read. It is never filled in.

*Two readers.* `zones.js` does the same in the browser as `zones.py` on the server. A test reads every sample with both and allows no difference. Change them together.

*A correction* is tried on every document whose values are known. The page refuses it when a right value would turn wrong or a gap would be filled
with a wrong value. The server checks that a rule is well formed, that the person may teach, and that nobody saved in between (409). It does not repeat the trial.

*The paper's own mistakes* (a total that does not add up, a second copy that differs) come from the checks of the pipeline. They are kept as questions and
never become reading rules.

The state is one record per document type in the store. Scans need the `ocr` extra. Without it they are shown in no group.

## Learning

When a reviewer picks a record and ticks *remember*, the text on the document becomes an alias for that record,
scoped the way the matcher is (an item number is learned for one customer, not for all). Nothing is trained: an
alias is a row that can be read, counted and removed. If the reference data later gives a confident different
answer, the document is flagged instead of following the alias.
