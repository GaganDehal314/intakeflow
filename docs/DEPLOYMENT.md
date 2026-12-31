# Deployment & first-client requirements

What a client needs to provide, how IntakeFlow is deployed for them, and the pilot
process for the first customers. Written to be shared (in part) with prospects.

---

## 1. Deployment options

| Option | Who hosts | When to offer |
|---|---|---|
| **A. Client-hosted container** (default) | Client's VM / server / cloud account, one Docker container | Clients who want it "inside our environment and fully owned by us" (as in the original job post); regulated or IT-conservative manufacturers |
| **B. Managed single-tenant** | You run one container per client in your cloud account (isolated VM or container + volume per client) | Small clients without IT staff; fastest pilots |
| **C. Client cloud + client model account** | Client-hosted, with inference through *their* AWS Bedrock or Google Vertex AI account | Clients that require documents never leave their cloud tenancy |

For option B there is a ready setup for Google Cloud and Cloudflare, from about $4 a month: [deploy/gcp](../deploy/gcp/README.md).

Same image for all three. One install serves one company. For demos, or several clients handled by the same people, [tabs](CONFIGURATION.md#tabs-several-clients-in-one-install) keep
their documents apart in one install. Everybody who may sign in sees every tab: a client who signs in needs a container of their own.

## 2. Infrastructure requirements (per client)

| Item | Minimum | Notes |
|---|---|---|
| Host | 2 vCPU, 4 GB RAM, 20 GB disk | An estimate, not a load test: the waiting is for the model, and rendering pages is the only CPU work |
| OS / runtime | Any Linux with Docker 24+ (or Windows Server with Docker/WSL2); or Python 3.11+ directly | `docker compose up -d` |
| Storage | Persistent volume for `tenant/data` (job DB + original files) | Back up daily; size ≈ average PDF size × documents × retention days |
| Network egress | HTTPS to the model provider (`api.anthropic.com`, or the client's Bedrock/Vertex endpoint), `graph.microsoft.com` + `login.microsoftonline.com` (M365) or `api2.frontapp.com` (Front) or the IMAP host | No inbound access needed except for the review UI |
| Review UI access | Internal network / VPN, behind a TLS reverse proxy (Caddy, nginx, Azure App Proxy) | Compose binds to localhost. Accounts or single sign-on are built in; set `auth.public_url` |
| ERP import location | The folder the ERP import job watches, mounted into the container (SMB/NFS share), or SFTP credentials, or an HTTPS endpoint | Write access only to that location |
| Time sync | NTP | Date rules (ship date in the past) depend on it |

`docker build --build-arg EXTRAS= .` leaves out the large optional parts (0.6 GB instead of 1.8 GB). It then runs with 1 GB of memory, without marks on scans, Postgres, SFTP and Microsoft 365.

## 3. What the client provides

### Access
1. **Mailbox access** (one of):
   - *Microsoft 365*: an Entra ID (Azure AD) app registration with the **`Mail.ReadWrite` application
     permission** (admin consent), its tenant ID, client ID and a client secret; plus an
     **Exchange Online application access policy** restricting the app to the orders mailbox only
     (`New-ApplicationAccessPolicy -AccessRight RestrictAccess -AppId <id> -PolicyScopeGroupId <orders-mailbox-group>`).
     Folder names for processed / needs-review mail.
   - *Front*: an API token scoped to the orders inbox, and the inbox ID.
   - *Gmail / IMAP*: a dedicated mailbox with an app password (or forward orders into one).
   - *No mailbox access yet*: a drop folder or SFTP location where they forward/save PDFs. Good for week one of a pilot.
2. **Model access**: either we supply the Claude API key (managed option), or the client
   provides an Anthropic API key, or Bedrock/Vertex access with Claude models enabled.
3. **ERP import location**: path/share or SFTP or endpoint, and a service account that can write there.

### Data
4. **ERP import specification**: the file layout their ERP's sales-order import expects
   (a sample file that imports successfully is ideal), and how it is triggered (watched
   folder, scheduled job, manual).
5. **Reference exports** (CSV/XLSX, or read-only DB/API access), refreshed at least daily:
   customers (incl. known aliases), ship-to addresses, items (incl. legacy numbers),
   customer part-number cross-reference, units of measure and valid UOMs per item,
   price lists / contract prices, payment and freight terms.
6. **Sample documents**: 30–100 recent real POs covering their top senders *and* the
   messy ones (faxes, scans, handwritten forms, multi-page with T&Cs), ideally with the
   ERP order each one became (for measuring accuracy).
7. **Business rules**: price tolerance, which checks should block vs warn, duplicate
   handling, how to treat unknown items/ship-tos, required fields for their import.

### People
8. A **project owner** (customer-service lead), 1–3 **reps** to use the review queue
   during the pilot, and an **IT contact** for mailbox, network and ERP-import access.

## 4. Security & compliance talking points

- Single-tenant: each client's documents, config and database live only in their container/volume.
- Least privilege: mailbox access restricted to one mailbox; write access only to the import folder; ERP read access via exports or read-only accounts. Records are created only through the ERP's own API or import, never by writing to its tables.
- Secrets via environment variables / secret store, never in config files.
- Model provider: document content is sent to the configured provider (Claude API, or the
  client's own Bedrock / Vertex account) for processing. Review the provider's data-retention
  terms with the client; enterprise agreements may offer stricter retention.
- Full audit trail per document: who/what extracted, matched, edited, approved, exported.
- Retention: originals and job data kept for a configurable period (default 90 days); deleted automatically twice a day. Documents waiting for a person are kept.
- Review UI auth: accounts with three roles, OpenID Connect single sign-on, API keys. See [SECURITY.md](../SECURITY.md).

## 5. Pilot plan (first clients)

| Week | Activities | Exit criteria |
|---|---|---|
| 0 – Discovery (1–2 calls) | Collect items 4–7 above; run `intakeflow discover` on samples; agree success metrics | Signed pilot agreement, samples + exports received |
| 1 – Configure offline | Build config; write a cases file from the samples and their ERP orders; `intakeflow eval` after every change; tune fields, matchers, rules; compare output to the real ERP orders | ≥ 95% field-level accuracy on header fields, correct item/UOM resolution on known items, every error case flagged |
| 2 – Shadow mode | Connect the mailbox (or drop folder); `on_error: hold`, `on_warning: hold`; output to a *staging* folder; reps keep keying orders and compare | Reps agree flags are useful; no silent errors found |
| 3–4 – Assisted live | Output to the real import folder; reps approve from the review queue | Measured time per order, % orders exported without edits |
| 5 – Steady state | Relax `on_warning: export_with_flags` where proven; add more document types/senders | Go/no-go for subscription |

Suggested pilot success metrics: minutes of keying saved per order, % of orders
needing zero edits, % of errors caught before ERP import, time from email to ERP order.

## 6. Operations

- Health: `GET /health` (Docker healthcheck included). Logs to stdout.
- Upgrades: pull new image, `docker compose up -d`; config and data persist in the volume.
- Config changes: edit `config.yaml`, run `intakeflow check`, restart. The company's own Instructions need neither. Test it first with
  `intakeflow eval --replay` on recorded answers.
- Backups: the `tenant/` directory (config, reference, data). With SQLite use `sqlite3 data/jobs.db ".backup copy.db"`
  or stop the container first: copying a database in use can give a broken file. With Postgres, `pg_dump`.
- Several servers: use Postgres and put `data/` on shared storage. With SQLite run exactly one.
- Locked out: `intakeflow user password -c config.yaml EMAIL`.
- Erase on request: `intakeflow cleanup` applies the retention settings at once.
- Cost per document: shown on the dashboard, estimated from tokens at list prices. Measured figures are in
  [ACCURACY.md](ACCURACY.md).

## 7. Before the first paid client

- [ ] Switch `agents.provider` from `claude_code` to `anthropic`, `bedrock` or `vertex`. Claude Code is for development.
- [ ] Measure accuracy on their documents (section 5, week 1). Ours are mostly generated.
- [ ] Try the ERP preset in their sandbox account.
- [ ] Agree terms, a data processing agreement, support hours and price.

## 8. First install, step by step

```bash
docker build -t intakeflow:1.0.0 .
mkdir tenant && sudo chown 10001 tenant
docker run --rm -v $PWD/tenant:/tenant intakeflow:1.0.0 intakeflow init /tenant --template purchase_order
# edit tenant/config.yaml, put your exports in tenant/reference/
cp .env.example .env          # fill in the model key and the first administrator
docker compose run --rm intakeflow intakeflow check -c /tenant/config.yaml
docker compose run --rm intakeflow intakeflow test-connections -c /tenant/config.yaml
docker compose up -d
```

Reverse proxy, for example with Caddy: `intake.example.com { reverse_proxy 127.0.0.1:8080 }`.

For Postgres, set `POSTGRES_PASSWORD` in `.env`, add
`storage: {database_url: "postgresql+psycopg://intakeflow:${POSTGRES_PASSWORD}@postgres/intakeflow"}` to the
config, and start with `docker compose --profile postgres up -d`.
