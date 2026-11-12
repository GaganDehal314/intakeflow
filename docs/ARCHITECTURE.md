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
                        dedupe by file SHA-256
                                   │
                ┌──────────────────▼──────────────────┐
                │ 1. ClassifierAgent  (Claude, low)    │  which attachments are POs / invoices / neither
                └──────────────────┬──────────────────┘
                     normalize: images & multi-page TIFF faxes → PDF
                ┌──────────────────▼──────────────────┐
                │ 2. TriageAgent      (Claude, low)    │  only for scans / >2 pages: page roles
                │    cover sheet · T&C · blank · PO    │  + rotation → cleaned, upright PDF
                └──────────────────┬──────────────────┘
                ┌──────────────────▼──────────────────┐
                │ 3. ExtractionAgent  (Claude, high)   │  schema generated from tenant fields;
                │    value + confidence + evidence     │  structured outputs (JSON schema)
                └──────────────────┬──────────────────┘
                ┌──────────────────▼──────────────────┐
                │ 4. MatchingAgent                     │  deterministic scoring vs ERP tables,
                │    header first, then lines          │  one batched Claude tie-break per level
                │    + enrichment (prices, UOMs)       │  for ambiguous cases only
                └──────────────────┬──────────────────┘
                ┌──────────────────▼──────────────────┐
                │ 5. ValidationAgent  (no model)       │  required fields, confidence policy,
                │                                      │  price / qty / totals / dates / dupes
                └──────────────────┬──────────────────┘
                     review policy: errors → hold, warnings → export with flags (configurable)
                      │                                   │
          ┌───────────▼──────────┐            ┌───────────▼────────────┐
          │ Review UI (reps fix, │──approve──►│ 6. ExportAgent         │ CSV per order → folder /
          │ matching re-runs)    │            │    + .flags.json       │ SFTP / webhook (atomic)
          └──────────────────────┘            └────────────────────────┘
                                   connector.mark(processed | review | ignored | failed)
```

## Components

| Path | Responsibility |
|---|---|
| `config.py` | Tenant config schema (pydantic). The whole customisation surface. `${ENV}` expansion for secrets |
| `connectors/` | `fetch()` new messages without marking them; `mark()` the outcome (move folder / tag / mark read). Microsoft Graph, Front, IMAP, folder |
| `pdf.py` | Image/TIFF → PDF, text-layer detection, page rendering, page subsetting and rotation |
| `llm.py` | The only place that calls Claude. Structured outputs, streaming, prompt caching of the stable tenant instructions, refusal fallback, usage accounting, record/replay |
| `agents/classifier.py` | Email + attachment triage |
| `agents/triage.py` | Page roles and rotation for scans, faxes and multi-page files |
| `agents/extraction.py` | Builds the JSON schema and prompt from field definitions; returns values with confidence, page and evidence |
| `reference.py` | Loads reference tables (CSV, XLSX, SQL, HTTP); scoring functions; matcher and enrichment engine |
| `agents/matching.py` | Runs matchers, batches ambiguous cases into one model call, applies results, raises match flags |
| `agents/validation.py` | Built-in checks and declarative rules |
| `agents/export.py` | Renders the import file from the column mapping; delivers atomically |
| `agents/discovery.py` | Onboarding: proposes a tenant config from sample PDFs + the ERP import template |
| `orchestrator.py` | Runs the pipeline, applies the review policy, review actions (edit, approve, reject, retry) |
| `store.py` | SQLite job store, original files, audit events |
| `api.py` | REST API and review UI |
| `cli.py` | `init`, `discover`, `check`, `process`, `run`, `serve`, `demo`, `jobs` |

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

All agents default to `claude-opus-5-5`; each agent's model and effort are configurable
per tenant (`agents:`), e.g. to trade cost for accuracy on high-volume clean documents.
The model provider can be the Claude API, Amazon Bedrock or Google Vertex AI so inference
can run inside a client's own cloud account. Refusal fallback is enabled on the Claude API.

Stable per-tenant instructions (system prompt with field definitions) are marked for
prompt caching, so repeated documents for the same tenant reuse that prefix.

## Data handling

- Original files are stored by SHA-256 under `data/files/` (dedupe and retry);
  `storage.keep_documents_days` documents the intended retention (enforce with a cron
  job or object-store lifecycle rule).
- Jobs and audit events in SQLite (`data/jobs.db`). For multi-instance deployments swap
  `store.py` for Postgres; the interface is small.
- No document content is sent anywhere except the configured model provider and the
  configured destinations.
