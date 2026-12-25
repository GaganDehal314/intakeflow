# Connections into the client's environment

How competing products connect to a client's systems on both ends of the workflow, and
what connections IntakeFlow needs. Research from November 2026; vendor sources are
marketing or help-centre material unless they are ERP vendor documentation.

**Short answer.** The two-connection model (where documents arrive, and the ERP) is how
every product in this category is built. Two refinements matter:

1. The ERP connection is **two-way**: the product *reads* master data (customers, ship-tos,
   items, cross-references, UOMs, prices, often stock) and *writes* orders, and the better
   products also *read back* the result (the ERP order number or the posting error).
2. A working deployment needs **three more connections** that are easy to forget: the AI
   model provider, the client's identity provider (for reviewer sign-in), and, for
   on-premise ERPs, a network path through the client's firewall. Sending email back to
   buyers is an optional sixth.

---

## 1. What competitor products do

| Product | Processes handled | Documents in | How data reaches the ERP |
|---|---|---|---|
| **Conexiom** | Sales-order automation, order acknowledgements, AP invoices | Emailed and file-based POs (sits beside existing EDI; Outlook integration) | EDI 850 into the client's existing EDI flow, flat file over SFTP, SAP IDoc, SOAP/REST to an integration gateway or middleware, direct REST APIs for S/4HANA; AP invoices are turned into EDI 810s. Claims 40+ ERPs [1][2] |
| **Esker** | Full order-to-cash and source-to-pay suite (orders, AR, AP, procurement) | Email, fax, EDI, portals | Certified connectors: a SAP on-stack extension that **simulates then creates** the sales order and returns the SAP order number; Oracle EBS connector pushes orders and **surfaces posting errors** back in Esker; original document archived and linked to the ERP record; APIs or flat files for other ERPs [3] |
| **Rossum** | Document AI for AP, procurement, logistics | Email, API, SFTP/S3 | Master data **replicated into Rossum on a schedule** (via API or SFTP drop) for matching; configurable export pipelines (format → REST call → evaluate response → SFTP/S3 upload); certified SAP, Coupa, NetSuite integrations [4] |
| **Workist** | Orders and price inquiries → sales orders / estimates | Email, PDF | NetSuite: **live lookups** of customers, items, inventory and addresses via SuiteQL; creates Sales Orders/Estimates via SuiteTalk REST; File Cabinet via SOAP; one token-based auth; no middleware or custom code in the tenant [5] |
| **WizCommerce, Proton.ai** | AI order and quote entry for distributors | Email, PDF, spreadsheets, scans | Cross-reference matching learned from rep corrections, draft routed to a rep, then into the ERP (Epicor, NetSuite) [6] |
| **Hypatos** | Order-acknowledgement agent | Supplier confirmations | Reconciles acknowledgements against open orders [7] |
| **NetSuite Bill Capture** | AP invoices only, inside NetSuite | Email or drag-and-drop | Native: matches to vendors, items and POs (2/3-way) [8] |

### How they collect documents (connection 1)

| Approach | How it works | Trade-off |
|---|---|---|
| **Direct mailbox connection** (Graph/OAuth for Microsoft 365, Gmail API, IMAP) | Admin-consented app reads the orders mailbox and moves or labels processed mail | Most robust; needs admin consent and app credentials; avoids tenant forwarding restrictions [9] |
| **Forwarding address** (`orders@client.vendor-domain`) | Client sets an Outlook/Gmail rule to forward copies | Easiest to set up, but Microsoft 365 tenants often block auto-forwarding, and the product can't mark the original mail [9] |
| **File drops** (SFTP/S3, scan-to-folder, fax server) | Product polls a location | Covers faxes, scanners and EDI-adjacent flows [4] |
| **EDI / portals / API upload** | Structured feeds or upload screens | Large customers; Conexiom explicitly targets what EDI does not reach [1] |

### How they connect to the ERP (connection 2)

| Flow | Patterns seen | Notes |
|---|---|---|
| **Read master data** | *Replicated* on a schedule (Rossum: API or SFTP drop into its database) **or** *live lookups* (Workist: SuiteQL per document) | Replication works behind firewalls and with any ERP; live lookups give fresh stock and prices |
| **Write the order** | (a) Native ERP API, usually as a *draft / pending approval* order; (b) EDI 850 into the client's existing EDI translator; (c) flat file via SFTP or a watched folder; (d) middleware/iPaaS (Celigo, Boomi, SAP PI) | Every serious vendor offers more than one, because ERPs and IT policies differ |
| **Read back the result** | ERP order number returned to the product (Esker/SAP); posting errors shown in the product (Esker/Oracle) | Closes the loop: the rep sees "SO 104512 created" or "item inactive in ERP" without opening the ERP |
| **Attach the original** | Original PDF archived and linked to the ERP record (Esker/SAP; Workist uses NetSuite's File Cabinet) | Audit trail inside the ERP |
| **Pre-commit checks** | Pricing/availability simulation (Esker), inventory and address lookups (Workist) | Catches problems before the order exists |

**Scope on the ERP end.** None of these products takes over the ERP. They read reference
data, create one document type (sales order, estimate or bill) through a supported channel,
let the ERP run its own pricing, credit and approval logic, and report what happened.
That is also IntakeFlow's design.

---

## 2. Connections IntakeFlow needs

```
                         ┌──────────────── client environment ─────────────────┐
  buyers ── email ──►  ① Mailbox (M365 / Front / Gmail-IMAP) or ① drop folder / SFTP
                         │        ▲ read, move/tag     ▲ ⑥ send ack / clarification (optional)
                         ▼        │                    │
                    ┌────────────────────────────┐   ③ AI model provider
                    │         IntakeFlow         │──►  (Claude API, or the client's own
                    │ agents · review UI · store │      Bedrock / Vertex account)
                    └────────────────────────────┘
                      ▲ ④ reviewer sign-in (SSO)        │
                      │  client identity provider       │
                      │                                 ▼
                 ② ERP  ◄── read master data  (customers, ship-tos, items, xref, UOM, prices, stock)
                        ◄── write orders       (file / SFTP / webhook, NetSuite, QuickBooks, REST)
                        ──► read back result   (record number or error)
                        ⑤ network path for on-premise ERPs: run inside the network, or VPN / agent
                         └──────────────────────────────────────────────────────┘
```

| # | Connection | Required? | Direction | IntakeFlow today | Client provides |
|---|---|---|---|---|---|
| ① | **Document intake**: mailbox or drop folder | Yes | Read, plus move/tag/mark-read | Microsoft Graph, Front, IMAP, folder (SFTP landing, scan, fax). Testable alone with `intakeflow inbox` | Admin-consented app (M365 `Mail.ReadWrite`, limited to one mailbox) or API token or app password, and folder names |
| ②a | **ERP read**: master data | Yes | Read | CSV/XLSX exports, read-only SQL, HTTP/JSON, NetSuite SuiteQL or QuickBooks queries | Exports or a read-only account; for NetSuite, data carrying internal IDs (saved search or SuiteQL) |
| ②b | **ERP write**: orders | Yes | Write | CSV, Excel or JSON to a watched folder or SFTP, webhook, or a record through NetSuite, QuickBooks Online or any REST API | Import folder/SFTP plus the ERP import job, or API credentials with create-order permission |
| ②c | **ERP read-back**: result | Strongly recommended | Read | Record number, link and errors are shown for NetSuite, QuickBooks and REST. **Gap** for file imports: the import's own log is not read | Import log/error folder, or API response |
| ③ | **AI model provider** | Yes | Outbound HTTPS | Claude API, Bedrock or Vertex (`claude_code` for development only) | Nothing (managed), or their own Bedrock/Vertex account when documents must stay in their cloud |
| ④ | **Identity / SSO** for the review UI | Yes in production | Inbound auth | Accounts with roles, OpenID Connect single sign-on, API keys | Entra ID / Okta app registration, or a VPN-only deployment |
| ⑤ | **Network path** to on-premise systems | When the ERP or file share is on-premise | — | Solved by running the container inside the client network (default deployment) | A VM/host inside the network; for a hosted SaaS, a VPN or small on-premise agent |
| ⑥ | **Outbound email** (acknowledgements, clarification requests, rep alerts) | Optional | Send | **Gap** | Extra `Mail.Send` permission on the same mailbox app; client approval of what gets sent |

So clients should expect **two business connections** (① and ②), one **platform
connection** they mostly don't manage (③), and one **IT connection** (④). ⑤ only matters
for on-premise systems, and ⑥ is an upsell.

### Not tried on a live account yet

The NetSuite and QuickBooks clients follow the vendors' documentation and are tested against simulated answers.
**They have not run against a real account**, and neither have the SAP (`sap_sales_order`) and Business Central (`business_central_sales_order`) presets. Try a preset in a NetSuite sandbox or QuickBooks sandbox company
first; custom forms, required fields and tax setup differ per account and usually need a line or two in the body.
NetSuite integrations use OAuth 2.0 with a certificate, because NetSuite stops accepting token-based
authentication for new integrations in 2027.1.

### Still open, in priority order

1. Read the import log of file-based ERPs, so a refused file shows up in the review queue.
2. Attach the original PDF to the ERP record (NetSuite File Cabinet).
3. Stock and credit checks before the order is sent. An `inventory` table and a rule already do this where the data can be read.
4. Outgoing email: acknowledgements and questions to the sender, only with an explicit setting per company.

### Security posture to state in sales conversations

- Least privilege on each connection: one mailbox, read-only master data, create-only
  permission for one ERP transaction type, write access to one import folder.
- Orders land in the ERP as *pending approval* (or go through the client's own import job),
  so the ERP's pricing, credit and approval controls still apply.
- Self-hosted by default: documents only leave the client network to reach the model
  provider, and with Bedrock/Vertex even that stays inside the client's cloud account.

---

## Sources

1. [Conexiom for SAP (PDF)](https://conexiom.com/hubfs/PDFs/Cut-Costs-and-Focus-Staff-with-Conexiom-for-SAP-2023.pdf?hsLang=en) · [What is EDI capability (Conexiom)](https://conexiom.com/blog/what-is-edi-capability-and-why-does-it-matter) · [Conexiom AP invoice datasheet](https://conexiom.com/hubfs/APInvoiceAutomationDatasheet.pdf?hsLang=en) · [Conexiom Outlook integration](https://help.conexiom.com/knowledge-base/integrat-outlook-email)
2. [Conexiom on ERP Research](https://erpresearch.com/erp-add-ons/distribution/conexiom) · [Conexiom reviews (G2)](https://www.g2.com/products/conexiom/reviews)
3. [Esker SAP clean core solution summary](https://www.esker.com/sites/default/files/2026-07/004-Esker-ECS-SAP-Clean-Core-Solution-Summary-EN.pdf) · [Esker SAP integration](https://www.esker.com/business-needs/erp-integration/sap-integration/) · [Esker Oracle EBS integration](https://www.esker.com/company/press-releases/esker-announces-new-order-processing-integration-capabilities-oracler-e) · [Esker order management](https://www.esker.com/solutions/order-management/)
4. [Rossum export pipelines](https://knowledge-base.rossum.ai/docs/export-pipelines) · [Rossum SFTP and S3](https://knowledge-base.rossum.ai/docs/sftp-and-s3-importsexports) · [Rossum NetSuite technical 1-pager](https://rossum.ai/wp-content/uploads/2024/07/Netsuite-integration-–-Technical-1-pager.pdf) · [Rossum Coupa technical sheet](https://rossum.ai/wp-content/uploads/2025/12/Technical-data-sheet-Rossum-Coupa.pdf) · [Rossum SAP master data management](https://rossum.ai/blog/sap-partnership-launch-and-sap-master-data-management/)
5. [Workist NetSuite integration](https://www.workist.com/en/erp-integrations/netsuite)
6. [WizCommerce AI order entry](https://knowledge.wizcommerce.com/processing-orders-with-ai-order-entry) · [Proton.ai order & quote automation](https://www.proton.ai/order-and-quote-automation)
7. [Hypatos order acknowledgement agent](https://www.hypatos.ai/solutions/agents/order-acknowledgement) · [What is order acknowledgement (Conexiom)](https://conexiom.com/blog/what-is-order-acknowledgement-and-why-is-it-important?hsLang=en)
8. [NetSuite Bill Capture](https://www.netsuite.com/portal/products/erp/financial-management/finance-accounting/accounts-payable-software/invoice-management/invoice-capture.shtml)
9. [Forwarding vs. mailbox connection for O365 (Globus AI)](https://intercom.help/globusai/en/articles/12856846-forwarding-of-emails-for-parsing-for-o365-using-exchange-online) · [Email forwarding setup (Agave)](https://ap-docs.agaveapi.com/docs/getting-started/email-forwarding-setup) · [Outlook auto-forward (Matil)](https://matil.ai/en/blog/automatically-forward-emails-in-outlook)
10. On-premise access patterns: [Integration Hero Sage/Epicor connectors](https://www.clarity-ventures.com/integrations/epicor-sage-50) · [IntegrateIQ Epicor (site-to-site VPN)](https://integrateiq.com/enterprise/services/epicor-integration-services/)
