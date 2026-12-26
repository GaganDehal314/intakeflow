# Setting it up for a company

Needs Python 3.11 or later. Everything here runs in this folder's own environment.

```bash
cd parts_matching
uv sync --extra dev                       # or: python -m venv .venv && .venv/bin/pip install -e .. -e ".[dev]"
.venv/bin/partsmatch demo                 # the made-up company, no key needed: http://127.0.0.1:8090/parts
```

## 1. Create the company and its records

```bash
.venv/bin/partsmatch init my-company --empty
```

This writes every table with its headings and nothing else. Put your exports into `my-company/reference/`
([DATA.md](DATA.md) lists the columns; tables you do not have stay empty), or read them from your database:
add `apply_presets: [erp/database.yaml]` to `config.yaml`, set `PARTS_DB` to a read-only login and adjust the queries in
`my-company/erp/database.yaml`.

```bash
.venv/bin/partsmatch check -c my-company/config.yaml
.venv/bin/partsmatch match "3/8-16 x 1 hex cap screw gr 5 zinc" -c my-company/config.yaml
```

`match` uses no model. Try fifty lines from old requests before going on: it shows what was read and why.

## 2. Settings in parts.yaml

| Setting | Default | Meaning |
|---|---|---|
| `price_tolerance_pct` | 1.0 | an order's price may differ this much from yours before a person sees it |
| `cost_tolerance_pct` | 1.0 | the same for a supplier's cost |
| `min_margin_pct` | none (15 in the starter file) | warns when a price leaves less |
| `short_stock` | `warning` | on orders: `warning` holds the order for a person, `info` lets it through as a back order |
| `read_sheets` | true | Excel and CSV lists with a clear heading are read by code, without a model |
| `check_source` | true | numbers and quantities have to be found on the page |
| `families` | `./families` | your own family files |
| `quotes`, `orders`, `supplier_quotes` | the three types in `config.yaml` | which document types are treated how |
| `tables` | as in DATA.md | other names for the tables |

## 3. The model, the inbox, sign-in

They work as in IntakeFlow and are set in `config.yaml`: see [CONFIGURATION.md](../../docs/CONFIGURATION.md) and [DEPLOYMENT.md](../../docs/DEPLOYMENT.md).
Set `ANTHROPIC_API_KEY`, or use Bedrock or Vertex. `partsmatch serve --poll` also fetches from the inboxes.

## 4. The ERP

Pick one of the files in `my-company/erp/` and name it in `config.yaml`:

```yaml
apply_presets: [erp/business_central.yaml]    # or netsuite, sap, rest; add erp/database.yaml to read records by query
```

Each file says at its top which variables it needs. They send the quantity in the item's own unit, so "2 boxes of 100"
arrives as 200. IntakeFlow's general presets send the printed number; this workflow refuses to start with them.

**What has been tested:** the REST file against a real local HTTP server, the database file against a real SQLite
database, SAP, Business Central and NetSuite against simulated answers only. Run the first orders into a test system.

## 5. Before going live

1. Run old requests whose outcome is known, and compare. Nobody can tell you the match rate on your records beforehand.
2. Leave `on_warning: hold` in `config.yaml` until people trust the results. Nothing is sent then without them.
3. Let one experienced person write the first instructions. Words that `check` lists as not understood come first.
