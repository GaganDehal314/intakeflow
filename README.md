# IntakeFlow

**Business documents in, checked ERP records out.**

Companies still retype orders, invoices, confirmations and certificates that arrive as email attachments.
IntakeFlow reads them, checks every value against the company's own ERP data, and creates the record or import file.
What it is sure about goes through. What it is not sure about waits for a person, with the problem marked on the page.

![A purchase order in review: the page on the left, what was read and what needs checking on the right](docs/images/review.png)

It is a front door to the ERP a company already has, not a replacement for it. It runs in one container, on the
company's own server if they want, and one YAML file holds everything that differs between companies.

## Try it in two minutes

No API key needed. The demo replays answers the model gave earlier on the sample documents.

```bash
uv venv && uv pip install -e .            # or: python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/intakeflow demo                 # then open http://127.0.0.1:8080
```

Eleven packs are ready, each with sample documents:

| `intakeflow demo --pack` | For | What it catches |
|---|---|---|
| `purchase_order` | Manufacturers, distributors | Wrong prices, unknown items, units, duplicates, impossible dates |
| `invoice` | Accounts payable | Price and quantity against the open PO, duplicates, arithmetic |
| `order_acknowledgement` | Purchasing | A supplier confirming other prices, quantities or dates, or leaving a line out |
| `import_entry` | Customs brokers, importers | Invoice, packing list and bill of lading that disagree; duty codes that differ from the parts library |
| `insurance_certificate` | Construction, property | Expired policies, limits too low, missing endorsements |
| `freight_invoice` | Shippers, logistics | Billed above the quote, extra charges nobody approved |
| `bill_of_lading` | Freight carriers | Class too low for the density, driver and shipper counts that differ, payer on hold, missing hazardous material details |
| `long_orders` | Made-to-order manufacturers | Options not offered on a model, old list prices, wrong contract discount, changes that come after production started |
| `food_orders` | Food producers | Discounts above the agreement, promotions that are over, wrong barcodes and tax numbers, in Spanish, Italian and English |
| `travel_retail_orders` | Travel retail suppliers | Broken case packs, wrong currency, replaced articles, reminders entered as new orders |
| `invoice_matching` | Accounts payable in Germany | Billed for more than arrived, price above the order, lost cash discount, wrong VAT |

`intakeflow showcase --pack bill_of_lading` turns one of the last five into a single web page to show a buyer: a messy document is read, the doubtful
value is asked about, the finished entry follows, then the buyer's own numbers and a trial.
`intakeflow dashboard --pack bill_of_lading` makes the page for the person who runs the desk: what went through, what waits and why, amounts in question, hours saved.
`intakeflow layouts --pack bill_of_lading` makes the page for the reading itself: 63 bills fall into 7 groups by their printed form, rules drawn from one
bill per group read the others, and a correction becomes a rule once it has been tried on every document. The same board is the page **Layouts** in the app.

Distributors of industrial parts have a workflow of their own in [parts_matching](parts_matching/README.md): requests in the customer's words, matched to the company's item records.

A new document type needs configuration, not code: `intakeflow discover` proposes a first version from a few samples.

## How it works

1. **Receive** from Microsoft 365, Gmail or any IMAP mailbox, Front, a folder, the API, or by dropping files on the screen. PDF, scans, faxes, Excel, Word, CSV.
2. **Sort**: which attachments matter, which pages belong together, which way is up.
3. **Read** every field, with the page it came from and how sure the model is.
4. **Match** customers, vendors, items and units to the ERP's records. Plain scoring first; the model only decides between close candidates.
5. **Check** with rules in the configuration, and against the other documents of the same shipment.
6. **Deliver**: NetSuite, QuickBooks Online, any REST API, SFTP, or a file in exactly the layout the ERP imports. The new record's number comes back.

When a person corrects a match, IntakeFlow remembers it if asked, shows it in a list, and forgets it on one click.

People steer the reading in their own words. Under **Instructions** they write who the company is and how single fields are to be read; under **Approve** they say
what is wrong with a document, and it is read again with an answer to every point.

![Feedback on an invoice: what the person wrote, what IntakeFlow answered, and the two values that changed](docs/images/feedback.png)

## What was measured

| Documents | Values read correctly | Sent with a wrong value | Model cost each |
|---|---|---|---|
| 31 made for this project, in six packs | 458 of 458 | 0 | $0.04 to $0.07 |
| 229 more made for five demos, 137 of them scans, photos, handwriting, mails or spreadsheets | 15,965 of 15,980 | 2, a unit written `case` instead of `cases` | $0.05 to $0.22 |
| 10 public samples made by others | 211 of 211 | 0 | about $0.10 |
| 50 long and difficult public files, 810 pages, first run | see [docs/ACCURACY.md](docs/ACCURACY.md) | 3, both causes fixed | $0.11 to $0.51 |

These are samples, mostly generated and mostly clean. **They are not a promise for your documents**; the first
week of a pilot measures that. Details, limits and how to repeat it: [docs/ACCURACY.md](docs/ACCURACY.md).

**Not proven yet:** the NetSuite, QuickBooks, SAP and Business Central connections are tested against simulated answers only. Try them in a
sandbox account first. See [docs/CONNECTIONS.md](docs/CONNECTIONS.md).

## Use it for a company

```bash
export ANTHROPIC_API_KEY=...                                   # or Amazon Bedrock / Google Vertex AI
intakeflow init ./acme --template purchase_order               # config and sample reference data
intakeflow check -c ./acme/config.yaml
intakeflow process -c ./acme/config.yaml order.pdf             # one document, start to finish
intakeflow serve -c ./acme/config.yaml --poll                  # review screen, API and mailbox
```

No ERP lists yet? `--template starter` reads orders and invoices, and every document waits for a person's approval.

For a server, use the container: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). For a site of your own on Google Cloud and Cloudflare, [deploy/gcp](deploy/gcp/README.md).

## Documentation

| | |
|---|---|
| [User guide](docs/USER_GUIDE.md) | For the people who review documents |
| [Configuration](docs/CONFIGURATION.md) | Fields, matching, rules, outputs, sign-in |
| [Connections](docs/CONNECTIONS.md) | Mailboxes and ERPs, and what is still open |
| [Deployment](docs/DEPLOYMENT.md) | Hosting, what a client provides, pilot plan, operations |
| [Hosting on Google Cloud](deploy/gcp/README.md) | One small machine behind a Cloudflare Tunnel: cost, setup, daily commands |
| [API](docs/API.md) | Send documents and fetch results from other systems |
| [Architecture](docs/ARCHITECTURE.md) | How the parts fit and why |
| [Accuracy](docs/ACCURACY.md) | What was measured |
| [Cost](docs/COST.md) | What a document costs with each model, and how the economy setting cuts it |
| [Security](SECURITY.md) | Protections, data handling, reporting a problem |
| [Changelog](CHANGELOG.md) | What changed, and how to upgrade from 0.1 |

## Development

```bash
uv pip install -e ".[dev,all]"
.venv/bin/python -m pytest -n auto              # includes replaying every labeled document
.venv/bin/ruff check .
uv pip install playwright && .venv/bin/playwright install chromium && .venv/bin/python -m pytest tests/browser
```

To develop without an API key, `agents.provider: claude_code` uses a signed-in Claude Code. A system that serves
clients must use `anthropic`, `bedrock` or `vertex`.

Proprietary; see [LICENSE](LICENSE).
