# Configuration guide

A client's whole setup is one YAML file plus their reference exports. Clients (or you,
during a trial) change behaviour by editing config — no code. Start from a template:

```bash
intakeflow init ./acme --template purchase_order   # see "Packs" below
intakeflow check -c ./acme/config.yaml              # validates + loads reference data
intakeflow process -c ./acme/config.yaml sample.pdf # one document end-to-end
```

Or bootstrap from the client's real documents:

```bash
intakeflow discover -s ./acme_samples -t ./acme_so_import_template.csv -r ./acme_exports \
  --tenant "Acme" -o ./acme/config.yaml
```

`discover` reads 3–5 sample PDFs, the ERP import file's header row, and the column
names of the reference exports, and proposes fields, aliases and the full output column
mapping. Review it, then add matchers (below).

Secrets: write `${ENV_VAR}` (or `${ENV_VAR:-default}`) anywhere in the file.

---

## Packs

| Template | Reads | Checks it against |
|---|---|---|
| `starter` | Orders and invoices, for a company without ERP lists yet | Itself: arithmetic, totals, duplicates. Every document waits for approval |
| `purchase_order` | Orders from customers | Customers, ship-tos, items, units, contract prices |
| `invoice` | Supplier invoices | Vendors, open PO lines, price and quantity, duplicates |
| `order_acknowledgement` | Supplier order confirmations | Our PO: price, quantity, dates, lines left out |
| `import_entry` | Commercial invoice, packing list and bill of lading | Each other, and the parts library (duty code, origin) |
| `insurance_certificate` | Certificates of insurance | What each vendor must carry: limits, dates, endorsements |
| `freight_invoice` | Carrier bills | The booking: quote, weight, approved extra charges |
| `bill_of_lading` | Bills of lading a carrier picks up | Payers and credit, delivery area, item classes, the density scale |
| `long_orders` | Long orders with option codes, and changes to them | Catalog, contract discount, the state of production |
| `food_orders` | Orders in Spanish, Italian and English | Customers, price conditions, promotions, check digits |
| `travel_retail_orders` | Orders of duty-free shops | Outlets, case packs, currency, prices, orders already entered |
| `invoice_matching` | Supplier invoices in German and English | Order lines, goods receipts, supplier terms |

Each comes with sample reference data. Replace the files in `reference/` with your own exports.

## Presets

`intakeflow preset` lists ready-made ERP connections; `intakeflow preset NAME` prints one with its setup steps. Use one with a line at the top of the config, which merges it underneath your own settings:

```yaml
apply_presets: [netsuite_sales_order]
```

The SAP and Business Central presets ask first whether the customer's order number is already there (`find`), because
these systems do not know our key. An order that someone else entered is not sent again: a person decides. Our own
order whose answer was lost is taken as delivered. SAP also needs `csrf: true` on the connection.

## Tabs: several clients in one install

The sidebar can hold up to 20 tabs beside the main workspace. Each tab is a folder `tabs/<id>/` next to the main `config.yaml`, made from
a template, with its own configuration, reference lists, documents, instructions, layouts, learned matches and dashboard. Change
`tabs/<id>/config.yaml` when a client needs other fields, checks or outputs, then restart.

An administrator adds a tab in the browser. On the machine: `intakeflow tab "Name of the client" -c config.yaml --template bill_of_lading`.
A running server shows it within half a minute.

| Comes from the main configuration, for every tab | Belongs to the tab |
|---|---|
| Accounts and sign-in, API keys, model provider and prices, `daily_limit_usd` (one limit for all together), `timezone`, how long data is kept, `workers` at most | Fields, matching, rules, outputs, connections, models and reading mode, inbox (`sources`; none at first) |

`review.approve_every_document: true` in the main configuration holds for every tab. The API of a tab is the usual one behind its address:
`/tab/<id>/api/...`. Everybody who may sign in sees every tab.

To remove a tab, stop the server and move its folder away. The folder holds all its documents, so back it up or delete it as you would the main data.

## Sections

### `sources`: where documents arrive

| type | Use for | Outcome marking |
|---|---|---|
| `msgraph` | Microsoft 365 / Outlook shared mailbox | marks read, moves to `processed_folder` / `review_folder` |
| `front` | Front shared inbox | tags conversation `processed_tag` / `review_tag` |
| `imap` | Gmail, Google Workspace, any IMAP | sets \Seen, moves to folder |
| `folder` | Scan-to-folder copiers, fax servers, SFTP landing, manual drops (PDF, TIFF, PNG, JPG, `.eml`) | moves file to `processed_path/<outcome>/` |

Several sources can be combined. Identical files (by SHA-256) are processed once.

### `document_types`: what to extract

```yaml
document_types:
  - name: purchase_order
    description: "A customer's purchase order ..."       # used by the classifier
    classification_hints: ["Purchase Order", "PO #"]
    extraction_instructions: |                           # house rules in plain English
      vendor_item_number is OUR item number ...
    header_fields:
      - {name: po_number, type: string, required: true, description: "...", aliases: ["P.O. No."]}
    line_item_fields:
      - {name: quantity, type: number, required: true}
```

Field types: `string`, `number`, `integer`, `date` (ISO), `boolean`, `enum` (with
`enum_values`), `address` (name, attention, line1, line2, city, state, postal_code,
country, phone). `required` fields missing on a document raise an error flag. Every
extracted value carries a confidence, page number and the verbatim evidence.

Rename a field, add one, or add a whole new document type (e.g. `remittance_advice`):
the extraction schema, prompt and review UI follow automatically.

### `reference`: ERP master data and matching

**Tables** — one entry per export:

```yaml
tables:
  customers: {source: csv, path: reference/customers.csv, list_columns: [alias_names, email_domains]}
  items:     {source: sql, dsn: "${ERP_DSN}", query: "SELECT item_no AS item_number, ... FROM items"}
  prices:    {source: http, url: "https://erp/api/prices", headers: {Authorization: "Bearer ${T}"}}
  uoms:      {source: xlsx, path: reference/uoms.xlsx, sheet: UOM}
```

`list_columns` hold several values separated by `|` (aliases, alternate domains).
Tables reload every `refresh_minutes`, or on `POST /api/reference/reload`.

**Matchers** — how a document entity is resolved to an ERP record:

```yaml
matchers:
  - name: item
    level: line                      # header | line
    accept_threshold: 0.95           # auto-accept at/above this (and clearly ahead of runner-up)
    review_threshold: 0.60           # between the two: AI tie-break (or flag)
    llm_tiebreak: true
    on_no_match: error               # error | warning | ignore
    when_field_missing: error
    strategies:                      # tried in order; first confident hit wins
      - name: customer_part_number
        table: customer_items
        scope: {customer_id: resolved.customer_id}     # filter rows first
        keys: [{field: line.customer_part_number, columns: [customer_part_number], method: normalized}]
        set: {item_number: item_number}                # copy into line.resolved.item_number
    enrich:                          # after matching, pull more ERP columns
      - {table: items, where: {item_number: line.resolved.item_number}, set: {base_uom: base_uom}}
```

Match methods:

| method | Compares | Good for |
|---|---|---|
| `exact` | trimmed strings | codes you trust |
| `normalized` | alphanumerics only, case-insensitive (`ABC-123` = `abc 123`) | part numbers, UOM codes, PO numbers, email domains |
| `fuzzy` | names with legal suffixes removed; tolerant of reordering, strict about missing words. On lines, a match whose numbers differ is never accepted by itself | customer/vendor names, descriptions |
| `address` | weighted ZIP, street number, street (St/Street, Ave/Avenue…), city, state. `columns` = [line1, city, state, postal_code] | bill-to / ship-to |
| `numeric` | numbers within 0.005 | amounts, pack sizes |

`address` looks for the street on both address lines, so "Bonded warehouse" on the first and "Port Road 3" on the second is found.

A strategy with `when: "header.get('payment_terms') == 'collect'"` is used only when the expression is true: the paying
party of a bill of lading is the shipper, the consignee or a third party depending on the terms.

Several keys in one strategy are combined by `weight` (only keys present on the document
count). Paths: `header.<field>[.<part>]`, `line.<field>`, `resolved.<key>`,
`line.resolved.<key>`, `meta.sender`, `meta.sender_domain`, `meta.subject`. In `set`, a
value starting with `=` is a literal (`price_source: "=contract"`).

Enrichments run in order and by default do not overwrite a value set earlier, which gives
fallbacks: put the contract-price lookup first and the list-price lookup second.
`required: true` + `message` flags when the lookup finds nothing (e.g. "UOM not set up
for this item").

Header matchers run before line matchers, so line matching can be scoped by the resolved
customer.

### `rules`: business validation

| type | Fields | Example |
|---|---|---|
| `required` | `fields` | extra required paths beyond field definitions |
| `regex` | `field`, `pattern` | PO numbers must look like `45\d{8}` |
| `range` | `field`, `min`, `max` | quantity > 0, line amount < 50,000 |
| `date_not_past` | `field`, `grace_days` | requested ship date not in the past |
| `date_order` | `field`, `other_field` | ship date before delivery date |
| `arithmetic` | `a`, `b`, `result`, `tolerance_pct` | qty × price = extension |
| `sum` | `field` (line), `result` (header) | lines add up to subtotal |
| `reference_compare` | `field`, `reference`, `tolerance_pct` | PO price vs ERP contract/list price |
| `packet_compare` | `field`, `other_document`, `other_field`, `aggregate`, `if_absent` | packing list quantity = invoice quantity |
| `coverage` | `table`, `where`, `column`, `field` | every line of our PO appears on the confirmation |
| `duplicate` | `field`, `scope_field` | PO number already exported for this customer |
| `expression` | `expression` (a safe subset of Python over `header`, `lines`, `line`, `resolved`, `meta`) | third-party freight requires a carrier account |

An expression may name what its message shows, with `values`:

```yaml
- id: discount_too_high
  type: expression
  level: line
  values: {asked: "line.get('discount_pct') or 0", agreed: "float(line.get('resolved').get('agreed_discount') or 0)"}
  expression: "asked <= agreed"
  message: "Line {line}: {asked}% discount asked, {agreed}% agreed"
```

`check_digit(kind, value)` tests numbers that carry their own check digit: `ean`, `nif` (Spain), `vat_it`, `vat_de`,
`gstin` (India) and `nit` (Colombia).

Every rule has `id`, `severity` (`error` / `warning` / `info`), optional `level: line`,
`message` (with `{value}`, `{reference}`, `{diff_pct}`, `{expected}`, `{line}`
placeholders) and `document_types` to scope it.

### `review`: when a human looks

```yaml
review:
  min_field_confidence: 0.80     # below -> low_confidence warning
  on_error: hold                 # hold | export_with_flags
  on_warning: export_with_flags  # hold | export_with_flags
  approve_every_document: false  # true: nothing is sent without a person
```

During a trial, set `approve_every_document: true` so reps approve everything, then relax it
once accuracy is proven on the client's own documents.

### `outputs`: the ERP import file (one per document type)

```yaml
outputs:
  purchase_order:
    layout: line_per_row          # line_per_row | header_detail | header_only
    filename: "SO_{resolved.customer_id}_{header.po_number}_{job_id}.csv"
    delimiter: ","                # "|" or "\t" for fixed ERP formats
    include_header_row: true
    line_terminator: crlf
    quote_all: false
    columns:
      - {name: ORDER_TYPE, value: SO}                               # constant
      - {name: CUSTOMER_NO, source: resolved.customer_id}
      - {name: PO_DATE, source: header.po_date, format: "%m/%d/%Y"}
      - {name: UNIT_PRICE, source: line.unit_price, format: ".4f"}
      - {name: FREIGHT, source: header.freight_terms, map: {collect: COL, "*": ""}}
      - {name: NOTES, source: header.shipping_instructions, transform: [oneline, "truncate:250"]}
      - {name: REVIEW_FLAGS, source: flags.codes}
    destinations:
      - {type: folder, path: //erp-server/imports/so}
      - {type: sftp, host: erp.acme.com, username: intake, private_key_path: /run/secrets/key, path: /in}
      - {type: webhook, url: "https://acme.example/api/orders", headers: {Authorization: "Bearer ${T}"}}
```

Extra sources available to columns: `line.line_no` (1-based), `flags.codes`,
`flags.count`, `flags.errors`, `meta.*`, `job.id`. Transforms: `upper`, `lower`,
`strip`, `oneline`, `digits`, `truncate:N`, `zfill:N`. With `header_detail`, use
`record_types: [H]` / `[L]` on columns. Files are written atomically; a `.flags.json`
sidecar is written alongside when there are flags.

### `agents`: models

```yaml
agents:
  provider: anthropic           # anthropic | bedrock | vertex | claude_code (development)
  triage_mode: auto             # auto | always | never
  daily_limit_usd: 5            # reading pauses until midnight (`timezone`) at this estimated cost; leave out for no limit
  verify: never                 # never | scans | always: a second, independent reading
  extractor: {model: claude-opus-5-5, effort: high, max_tokens: 128000}
```

`daily_limit_usd` compares the estimated cost of the day, at list prices, before each document. A document that is being read is finished, so the last one can go a little over.
Models without a known price need one under `pricing`.

What a company writes itself, on the **Instructions** page, is kept in the database with every version, not in this file. It is added to what the reader is told, after `extraction_instructions`.

`verify` reads the values that reach the ERP a second time and flags every disagreement. It roughly doubles the model
cost of a document; `scans` limits it to pages without a text layer.

`claude_code` sends every agent request through the locally installed Claude Code CLI
(headless `claude -p`, signed in with a Claude subscription) with the same system prompt,
content blocks and JSON schema as the API path. It is for development and evaluation
before an API key exists. Production deployments that serve clients must use `anthropic`
(API key), `bedrock` or `vertex`.

#### Economy reading

```yaml
agents:
  reading: economy                                         # full (default) | economy
  triage: {model: claude-opus-5-6, effort: low}            # which pages belong together: keep the large model here
  classifier: {model: claude-haiku-5-5, effort: low}       # single pages with one document: easy work for the smallest model
  extractor: {model: claude-opus-5-6, effort: high}        # reads what the cheaper steps could not settle
  # reader: {model: claude-haiku-5-5, effort: low}         # the first, cheap reading
  # confirmer: {model: claude-sonnet-5-6, effort: low}     # settles a doubt if it agrees; null: every doubt goes to the extractor
```

Each document is read by the cheapest means that code can confirm: the invoice data embedded in a ZUGFeRD or Factur-X PDF, then
the rules learned for the sender's form, then a small model that is told where things are on that form. Anything in doubt is read
again by a second model, and by the extractor if the two differ. Rules, matching and review stay the same.
[COST.md](COST.md) explains the checks and has the measurements.

- Forms are learned from documents that were sent and that the extractor read, or that a person approved or corrected. A cheap
  reading nobody looked at teaches nothing. With `serve` and `run` this happens in the background.
- Install the `ml` extra (`pip install "intakeflow[ml]"`) for the word reader. Without it the other checks still run.
- `job.meta.reading` says who read a document, and why it was read again.
- Do not give `triage` to a small model. Haiku split three long contracts into 3 to 6 documents, dropped the later modification of a
  fourth and took three bills in one scan for one. What sorting leaves out, no later check can see.
- Handwriting, and notices such as DUPLICATE or CANCELLED that a form did not carry before, always go to the extractor.
- Start with `full` for the first weeks at a new company. Then run `intakeflow eval` with both settings on the same cases.

### Measuring accuracy: `intakeflow eval`

```bash
intakeflow eval -c config.yaml --cases eval/cases.yaml [--provider claude_code]
```

A cases file lists documents with the email they came with and the values the ERP order
should contain (header fields, resolved ERP keys, every line's item / qty / UOM / price,
flags that must or must not appear). Each run uses a fresh job store and export folder and
writes `report.md` + `report.json` under `eval/runs/<timestamp>/`. In a pilot, build this
file from the client's samples and the orders their reps keyed, and re-run it after every
config change. The repository's own sets are in `eval/`; results are in [ACCURACY.md](ACCURACY.md).

`line_key: item_no` in a case pairs long line lists by that field instead of by position, so one missed line is one
mistake and not a wrong list. Sets of documents published by others are in [eval/public](../eval/public/README.md).

The report also counts documents that needed no edits, documents that went through without a person, and **silent
errors**: documents sent without a person that had a wrong value. That last number has to be zero.

#### The two pages for a buyer

`intakeflow showcase --pack NAME` and `intakeflow dashboard --pack NAME` each write one web page from a set's recorded answers. A set needs a
`showcase.yaml` next to its cases.

The first page walks a buyer through one document in five steps: the document, the question, the entry, their numbers, the trial. Its blocks:

| Key | What it is |
|---|---|
| `featured` | Cases with a line of their own words. The first one opens the page: pick a messy document with one clear question |
| `stops` | Per rule: `title`, `why`, `who` decides, `ask` (the question), `paper` and `ours` (the two figures to compare), `values`, and the answers `fix`, `accept` and `back` |
| `fix` | `label`, `note` and `set`: the values that change, as expressions. The answer is carried out in the product, so the entry shown is the one it would send |
| `calculator` | The starting figures of the savings estimate. They are shown as assumptions |
| `pilot` | `count` and `send`: how many documents a trial takes, and which |
| `strength` | What was right throughout, in a sentence. Needed as soon as one value of the set is wrong. The page always shows how many values were right, and docs/ACCURACY.md says which were not |
| `notes` | Where the data comes from. Says that the documents are samples. Leads with what is shown and does not list what has not been tested |

Text in braces is an expression as in the rules, `{own['price']|2}` with two decimals. The page never shows the model or what it costs.
On scans and photos the page points at a value with text recognition that runs locally: install the `ocr` extra (`pip install "intakeflow[ocr]"`).
The review screen uses it as well. Without it, scans show the page and the values but no marks.

The `dashboard` block says what the desk counts, in the expression language of the rules:

| Key | What it is |
|---|---|
| `number`, `date` | Header fields that name and date a document |
| `sender`, `size`, `unit` | Who sent it, how big it is (order value, weight) and in what: a currency sign or a unit |
| `stake` | Per rule, the amount in question, worked out on the line the rule stopped, for example `line.get('amount')` |
| `chart` | The pack's own chart: `by` and `amount`, `per: line` for lines, `when` to leave some out, `days` to add to a date, `order: date`, `top: 12` |

Second copies are listed but not added to totals, and amounts in two currencies are never added together. The pages show a finished
run. They are not connected to a live inbox: the review screen of `intakeflow serve` has its own dashboard for that.

`--record answers.json` keeps the model's answers. `--replay answers.json` runs the same set on them without a model:
use it to see what a change to matchers, rules or outputs does to real readings, at no cost.

#### The board of layouts

`intakeflow layouts --pack NAME` writes the page **Layouts** with a set's documents into one file to show around. Changes made there last until it is loaded
again. In the app the page needs no configuration: every document type has its own groups and rules.

Scans need words with their places. `words.json` beside a set's cases holds them, so that the demo and the tests run without text recognition. After changing
sample scans, install the `ocr` extra, delete the file and write it again:

```python
import json
from pathlib import Path
from intakeflow import board
from intakeflow.demo import run_demo

p = run_demo(Path("/tmp/bills"), "bill_of_lading")
board.collect(p, p.cfg.document_types[0])  # reads the scans; takes about two minutes
Path("eval/packs/bill_of_lading/words.json").write_text(json.dumps(board.record_words(p), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
```

### `connections` and record destinations

A destination can create a record instead of writing a file:

```yaml
connections:
  netsuite: {type: netsuite, account_id: "${NETSUITE_ACCOUNT_ID}", client_id: "...", certificate_id: "...", private_key_path: key.pem}
outputs:
  purchase_order:
    destinations:
      - type: netsuite            # netsuite | quickbooks | rest
        connection: netsuite
        record_type: salesOrder
        body:
          entity: {id: "$resolved.customer_id"}
          otherRefNum: "$header.po_number"
          item:
            items:
              - $each: lines
                item: {id: "$line.resolved.item_number|lookup:items.item_number.netsuite_id"}
                quantity: "$line.quantity|number"
```

| In a body | Means |
|---|---|
| `"$header.po_number"` | The value at that path. Empty values are left out |
| `"text {job_id}"` | Plain text; `{job_id}` is filled in. `$$` is a literal dollar sign |
| `"$path|number"`, `int`, `date`, `date:%m/%d/%Y`, `truncate:N`, `default:X` | Convert the value |
| `"$path|lookup:table.column.wanted"` | Find the row where `column` equals the value and use `wanted`. No row: the document is not sent |
| `"=4000|lookup:..."` | Start from a fixed value |
| `$each: lines` | Repeat this entry for every line, as `$line...` |
| `$if: header.freight_amount` | Leave the entry out when the value is empty or 0 |

`source: netsuite` (SuiteQL) and `source: quickbooks` read reference tables over the same connection; `rename` maps
their column names and `domain_columns` turns addresses into domains. `intakeflow test-connections` signs in to each.

### `auth`: who can sign in

```yaml
auth:
  public_url: https://intake.example.com       # needed for single sign-on and secure cookies
  password_login: false                        # single sign-on only
  session_hours: 12
  oidc:                                        # Entra ID, Okta, Google Workspace, any OpenID Connect provider
    issuer: https://login.microsoftonline.com/<tenant id>/v2.0
    client_id: "${OIDC_CLIENT_ID}"
    client_secret: "${OIDC_CLIENT_SECRET}"
    allowed_domains: [example.com]             # everybody there, and
    allowed_emails: [adviser@gmail.com]        # these people. Google needs one of the two
    admin_emails: [it@example.com]
    default_role: reviewer
```

Register `https://intake.example.com/auth/callback` as the redirect address with the provider.

### `storage`, `workers`, `dashboard`

```yaml
storage:
  data_dir: ./data
  database_url: postgresql+psycopg://user:pass@host/db   # default: SQLite in data_dir
  keep_documents_days: 90       # originals; null keeps them
  keep_data_days: null          # values and history
workers: 4                      # documents read at the same time
email_body_documents: false     # treat an email without attachments as a document
dashboard: {minutes_per_document: 6}   # measure this with the client; it drives "time saved"
```

### `plugins`: escape hatch

A plugin is a Python module on the path listed in `plugins:`. Optional functions:

```python
def after_extraction(job, cfg): ...          # normalise a sender's quirks
def after_validation(job, cfg): ...          # add custom flags: job.flags.append(Flag(...))
def before_export(rows, job, cfg): return rows  # last-mile file tweaks
```

Use sparingly; most needs are config.
