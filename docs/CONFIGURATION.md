# Configuration guide

A client's whole setup is one YAML file plus their reference exports. Clients (or you,
during a trial) change behaviour by editing config — no code. Start from a template:

```bash
intakeflow init ./acme --template purchase_order   # or: invoice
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
| `fuzzy` | names with legal suffixes removed; tolerant of reordering, strict about missing words | customer/vendor names, descriptions |
| `address` | weighted ZIP, street number, street (St/Street, Ave/Avenue…), city, state. `columns` = [line1, city, state, postal_code] | bill-to / ship-to |
| `numeric` | numbers within 0.005 | amounts, pack sizes |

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
| `duplicate` | `field`, `scope_field` | PO number already exported for this customer |
| `expression` | `expression` (Python expression over `header`, `lines`, `line`, `resolved`, `meta`) | third-party freight requires a carrier account |

Every rule has `id`, `severity` (`error` / `warning` / `info`), optional `level: line`,
`message` (with `{value}`, `{reference}`, `{diff_pct}`, `{expected}`, `{line}`
placeholders) and `document_types` to scope it.

### `review`: when a human looks

```yaml
review:
  min_field_confidence: 0.80     # below -> low_confidence warning
  on_error: hold                 # hold | export_with_flags
  on_warning: export_with_flags  # hold | export_with_flags
```

During a trial, set both to `hold` so reps approve everything, then relax `on_warning`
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
  provider: anthropic           # anthropic | bedrock | vertex | replay
  triage_mode: auto             # auto | always | never
  extractor: {model: claude-opus-5-5, effort: high, max_tokens: 64000}
```

`replay` answers from responses recorded with `intakeflow process --record`, for
regression-testing config changes against a client's sample set at zero model cost.

`claude_code` sends every agent request through the locally installed Claude Code CLI
(headless `claude -p`, signed in with a Claude subscription) with the same system prompt,
content blocks and JSON schema as the API path. It is for development and evaluation
before an API key exists. Production deployments that serve clients must use `anthropic`
(API key), `bedrock` or `vertex`.

### Measuring accuracy: `intakeflow eval`

```bash
intakeflow eval -c config.yaml --cases eval/cases.yaml [--provider claude_code]
```

A cases file lists documents with the email they came with and the values the ERP order
should contain (header fields, resolved ERP keys, every line's item / qty / UOM / price,
flags that must or must not appear). Each run uses a fresh job store and export folder and
writes `report.md` + `report.json` under `eval/runs/<timestamp>/`. In a pilot, build this
file from the client's samples and the orders their reps keyed, and re-run it after every
config change. `eval/cases.yaml` is the built-in 8-document PO set.

### `plugins`: escape hatch

A plugin is a Python module on the path listed in `plugins:`. Optional functions:

```python
def after_extraction(job, cfg): ...          # normalise a sender's quirks
def after_validation(job, cfg): ...          # add custom flags: job.flags.append(Flag(...))
def before_export(rows, job, cfg): return rows  # last-mile file tweaks
```

Use sparingly; most needs are config.
