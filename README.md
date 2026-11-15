# IntakeFlow

**Emailed PDF business documents → validated, ERP-ready import files.**

IntakeFlow watches an order inbox (Microsoft 365/Outlook, Front, Gmail/IMAP, or a scan/fax
drop folder), finds the emails that carry purchase orders (or invoices, or any document
type you configure), reads the PDFs — clean system PDFs, faxes, rotated scans, multi-page
files with cover sheets and T&Cs, handwritten forms — checks every value against the
client's ERP master data, flags anything uncertain for a human, and writes one import file
per document in exactly the layout the client's ERP already imports.

No per-customer templates: extraction is layout-agnostic. No per-client code: fields,
matching, rules and the output format are one YAML file.

## How it works

A pipeline of specialised agents, orchestrated by code (details in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

1. **Classifier** — which attachments are target documents (POs vs quotes, invoices, logos…)
2. **Page triage** — for scans/faxes/multi-page files: drop cover sheets and T&C pages, fix rotation
3. **Extraction** — every configured field with confidence, page and verbatim evidence
4. **Matching** — customers, ship-tos, items (incl. customer & legacy part numbers), UOMs and
   prices resolved against ERP reference tables; deterministic scoring first, AI tie-break
   only for ambiguous cases
5. **Validation** — price tolerance, qty × price, totals, dates, duplicates, freight terms, custom rules
6. **Export** — CSV per order to the ERP's watched folder / SFTP / webhook, plus a flags sidecar

Reps work a **review queue**: the original page next to the extracted data, flags that jump to
the field, inline fixes that re-run matching and validation, approve to export.

## Quick start

```bash
uv venv && uv pip install -e ".[dev]"     # or: pip install -e ".[dev]"
```

Offline demo (no API key: a scripted model processes two bundled sample POs):

```bash
.venv/bin/intakeflow demo ./demo-tenant
```

Open http://127.0.0.1:8080: one PO exported, one held with a price mismatch and an unknown
item to fix and approve. Exports land in `./demo-tenant/out/erp_import/`.

Real documents with Claude:

```bash
export ANTHROPIC_API_KEY=...
.venv/bin/intakeflow init ./acme                              # tenant from the PO template
.venv/bin/intakeflow check -c ./acme/config.yaml
.venv/bin/intakeflow process -c ./acme/config.yaml some_po.pdf
.venv/bin/intakeflow serve -c ./acme/config.yaml --poll        # review UI + inbox polling
```

Each stage also runs on its own:

```bash
# Extraction only (document-AI MVP): no inbox, no ERP data. JSON with evidence, optional flat CSV
.venv/bin/intakeflow extract some_po.pdf --csv out.csv
# Inbox only: test mailbox access, list/download what would be processed (read-only)
.venv/bin/intakeflow inbox -s inbox.yaml --download ./pulled
```

Onboard a new client from their own samples and ERP import template:

```bash
.venv/bin/intakeflow discover -s ./acme_samples -t ./acme_import_template.csv -r ./acme_exports -o ./acme/config.yaml
```

Measure accuracy on the labeled 8-document PO set (scans, faxes, handwriting, multi-page,
non-PO attachments). `--provider claude_code` uses a signed-in Claude Code CLI instead of an
API key, for development only:

```bash
.venv/bin/intakeflow eval -c src/intakeflow/templates/purchase_order/config.yaml --cases eval/cases.yaml --provider claude_code
```

Run the tests:

```bash
.venv/bin/python -m pytest
```

## Repository

```
src/intakeflow/
  agents/            classifier, triage, extraction, matching, validation, export, discovery
  connectors/        msgraph (M365/Outlook), front, imap, folder
  templates/         purchase_order/ and invoice/ tenant templates with sample reference data
  config.py          tenant configuration schema
  reference.py       ERP reference data loading + matching engine
  orchestrator.py    pipeline + review actions
  llm.py             Claude access (structured outputs, caching, fallback, record/replay)
  api.py             REST API + review UI
  cli.py             command line
docs/
  ERP_PRIMER.md      what ERP is, what it covers, how data gets back into one
  MARKET_AND_ERP_INTEGRATION.md  competitors, and how order data is matched/entered (NetSuite)
  CONNECTIONS.md     the connections into a client's environment, compared with competitors
  ARCHITECTURE.md    agent pipeline and design decisions
  CONFIGURATION.md   the customisation guide
  DEPLOYMENT.md      hosting options, client requirements, pilot plan
eval/                labeled 8-document PO set (make_po_set.py, cases.yaml) for `intakeflow eval`
tests/               end-to-end and unit tests (scripted model, no API calls)
```

## Status

v0.1: the full pipeline, connectors, review UI, two templates and docs are in place and
covered by offline tests. Not yet exercised against live mailboxes or the Claude API with
real client documents — see the packaging checklist in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
