# Market landscape & how extracted data gets into a client's ERP

Research notes (November 2026) on (1) what existing products in this space offer and
where IntakeFlow fits, and (2) how order data is actually matched and entered into an
ERP, with Oracle NetSuite as the worked example. Most market sources are vendor
material; capability and accuracy claims are the vendors' own, not independently verified.

---

## 1. Market landscape

### A. Order-to-cash (sales-order) automation specialists — the direct competitors

| Product | What they sell | Notes from sources |
|---|---|---|
| **Conexiom** | AI sales-order automation for manufacturers/distributors: capture emailed POs, map to ERP, push orders | Positioned as high-accuracy, focused on emailed customer POs; cites 40+ ERP integrations; quote-based pricing via demo/sales [1][2][3] |
| **Esker** (incl. Endeavor AI) | Broad order-to-cash *and* source-to-pay suite | Aimed at larger enterprises replacing whole order/AP processes [1][2] |
| **WizCommerce** (Ella) | AI order-entry assistant for wholesale: emails, PDFs, spreadsheets, scans → ERP-ready orders | Claims to learn customer part numbers, UOMs and preferences from rep corrections; Epicor/NetSuite content [4][5] |
| **Proton.ai** | Order & quote entry AI for distributors | Cross-reference matching of customer part numbers learned from order history; draft routed to a rep [5] |
| **Canals AI, Lucy, Go Autonomous, RightBound, OroCommerce SmartOrder** | Same category; Oro embeds it in a B2B commerce platform | Listed as alternatives in market comparisons [1][2] |
| **NetSuite-focused apps** (Anchor Group, Workist, ABBYY, GIR) | Email/PDF → NetSuite sales orders | Match customer + items to NetSuite records, create draft SOs, flag invalid items / inactive customers / price mismatches / duplicate POs / no inventory [6] |

**Common service bundle across the category:** multi-channel capture (email, PDF, scans,
spreadsheets; some add voicemail/portal), customer and item matching via cross-reference
tables, UOM and price checks, a human review/exception queue, write-back to the ERP as a
draft or pending order, and a learning loop where rep corrections become new mappings.
Pricing is mostly enterprise and quote-based.

### B. General document-AI / parsers (adjacent, cheaper)

**Rossum, Nanonets, Docparser, Parseur, Lido, ABBYY/Kofax.** They extract fields from
documents and export them (CSV/JSON/webhooks, some ERP connectors). Template-based tools
(e.g. Docparser) are cheap per document but do little or no master-data matching; Rossum
and Kofax offer matching inside procurement/AP workflows. Indicative prices run from tens
of dollars a month (Docparser credits) to roughly $18K/year starting points (Rossum,
estimated), with conflicting third-party figures [7].

### C. ERP-native capture

**NetSuite Bill Capture** (AP only): AI/OCR reads *vendor invoices* sent by email or
drag-and-drop, extracts vendor, invoice number, dates, amounts and PO number, shows a
split-screen review, and matches against vendors, items and purchase orders (2-/3-way)
while native approvals stay in place [8]. Add-ons such as **ZoneCapture** match bills to
existing POs [8]. Sources indicate NetSuite has **no native feature for turning a
customer's PDF purchase order into a sales order**, which is why the third-party apps in A
exist [6].

### Where IntakeFlow fits

| | Category A leaders | Generic parsers (B) | IntakeFlow today |
|---|---|---|---|
| Layout-agnostic extraction incl. faxes/handwriting | yes | partial (templates) | yes (measured: `eval/`) |
| Customer / ship-to / item / UOM / price matching | yes | little | yes, fully config-driven |
| Customer-part cross-reference | yes, learned from corrections | no | yes (table), learning loop on roadmap |
| Review queue with flags | yes | basic | yes |
| Native ERP write-back (draft order via API) | yes, 40+ ERPs | few | file/SFTP/webhook; NetSuite connector next |
| Inventory / credit checks before order | some | no | not yet (doable via reference tables) |
| Self-hosted, client-owned | rarely | rarely | **yes** (the original job post's requirement) |
| Usable as extraction-only MVP | no (sold as suites) | yes | **yes** (`intakeflow extract`) |

**Positioning:** the opening is mid-market manufacturers/distributors who want Category-A
capability but (a) need it inside their own environment, (b) can't justify enterprise
pricing, or (c) run a long-tail or legacy ERP where file import is the realistic path.

---

## 2. How extracted data gets matched and entered into an ERP

Across vendors and ERP documentation the pattern is the same; what differs is *where*
mapping tables live and *which channel* creates the record.

1. **Resolve the customer** to the ERP's customer ID: name and aliases, bill-to address,
   sender email domain, sometimes an account number printed on the PO.
2. **Resolve the ship-to** to an existing address record (or flag a new address).
3. **Resolve every item** to the ERP's internal item ID: our item number → customer part
   number cross-reference (scoped to that customer) → legacy/superseded numbers → UPC →
   description as a last resort. Prophet 21, for instance, keeps a Customer Part Number
   table that is applied automatically on entry [5]; NetSuite supports importing
   transactions using customer part numbers [9].
4. **Resolve the unit of measure** to a unit valid for that item, with conversions.
5. **Check price** against the customer's contract/price list; check terms, freight,
   duplicates, item active status, inventory and credit.
6. **Create the order through a supported channel**, usually as a *draft / pending
   approval* order so the ERP's own pricing, credit and approval controls still run [5][6].
7. **Route exceptions** to a person, never guess; turn their corrections into new
   cross-reference rows so the next order matches deterministically [4][5].

IntakeFlow implements steps 1–5 and 7 (exceptions); the correction→cross-reference loop
and the inventory/credit checks are the main gaps.

---

## 3. Worked example: Oracle NetSuite

### Channels for getting a sales order in

| Channel | How | Good for |
|---|---|---|
| **CSV Import Assistant** (Sales Order Import) | Upload/scheduled CSV; saved import maps | Lowest effort; no developer. Matches IntakeFlow's current file output |
| **SuiteTalk REST** | `POST /services/rest/record/v1/salesOrder` to create; `PUT .../salesOrder/eid:<externalId>` to upsert by external ID; batch upserts supported [10] | Real-time, returns the new order ID; needs an integration record + role |
| **SuiteQL** (REST query) | `POST` to the SuiteQL endpoint with a `q` query [10] | Reading master data (customers, items, prices, addresses) for matching |
| **SuiteTalk SOAP / RESTlets / SuiteScript** | Custom endpoints and logic inside NetSuite | Custom validation or bundling; requires NetSuite development |
| **iPaaS** (Celigo, Boomi, Workato) | Prebuilt NetSuite connectors with upsert actions [10] | Clients who already run one |

Authentication described by NetSuite integrators: token-based auth (OAuth 1.0a with
HMAC-SHA256) on an integration record and a dedicated role [6]; NetSuite also offers
OAuth 2.0 flows (confirm the machine-to-machine setup against Oracle's current docs
during implementation, since it was not covered by the sources reviewed here).

### What NetSuite requires from us (the important part)

- **References must be IDs, not names.** Oracle's Sales Order Import docs require the
  customer reference to be a unique identifier, the **internal ID or external ID**, not a
  name; items follow the same rule [9]. A common failure is "Invalid item reference key"
  when the item isn't available to the customer's subsidiary [9].
- **Use an external ID for idempotency.** Mapping a unique external ID onto each order lets
  re-sends update rather than duplicate (CSV), and enables REST upsert by `eid:` [9][10].
- **Lookups by external ID** are best done with SuiteQL, not record-list filters [10].
- Typical sales-order fields: customer (`entity`), customer PO number, dates, ship-to
  address/address-book entry, ship method, item lines (item, quantity, rate, units),
  memo/custom fields, and a pending-approval status for review. Confirm exact field IDs per
  account in the REST API Browser, since custom forms and fields vary [10].

### What this means for IntakeFlow

1. **Reference exports must carry NetSuite internal IDs.** For a NetSuite client the
   `customers`, `ship_to`, `items` and `units` tables come from saved searches or SuiteQL
   and include `internalid`; matchers `set:` those IDs (e.g.
   `set: {customer_internal_id: internalid}`), and the output columns use them. No code
   change is needed; it's config.
2. **Ship a NetSuite output preset** (CSV columns already in Sales Order Import shape, with
   `External ID = intakeflow-<job id>`) so a client can map a saved CSV import once.
3. **Build a `netsuite` destination** (next step): TBA-signed REST call creating the order
   as *Pending Approval* with `externalId` for idempotency, writing the returned NetSuite
   order number back onto the job, and a `source: netsuite_suiteql` reference loader so
   master data refreshes straight from the account.
4. **Close the learning loop**: when a rep confirms an AI match or fixes an item, offer to
   write the customer part number into the cross-reference (in NetSuite: the customer part
   number list), which is what the category leaders sell as "learns from corrections".

---

## Sources

1. [Best AI sales order automation (OroCommerce)](https://oroinc.com/b2b-ecommerce/blog/sales-order-automation) · [Conexiom alternatives (CB Insights)](https://www.cbinsights.com/company/conexiom/alternatives-competitors)
2. [Best document processing for supply chain (Parseur)](https://parseur.com/blog/best-document-processing-supply-chain) · [Conexiom on ERP Research](https://erpresearch.com/erp-add-ons/distribution/conexiom) · [Conexiom on Capterra](https://www.capterra.com/p/205134/Conexiom/reviews/2425333/)
3. [AI order automation: capture is only half the job (Conexiom)](https://conexiom.com/blog/ai-order-automation)
4. [Best PO-to-ERP automation software (WizCommerce)](https://wizcommerce.com/blog/best-po-to-erp-automation-software/) · [AI order entry (WizCommerce)](https://wizcommerce.com/blog/ai-order-entry/) · [AI order entry + NetSuite (WizCommerce)](https://wizcommerce.com/blog/ai-order-entry-software-integration-with-netsuite/)
5. [Order & quote entry automation (Proton.ai)](https://www.proton.ai/order-and-quote-automation) · [Prophet 21 order entry (Airdev)](https://www.airdev.co/erp/prophet-21/order-entry) · [Customer part cross reference (Stacksync)](https://www.stacksync.com/blog/electronics-genie-customer-part-cross-reference)
6. [NetSuite integration (Workist)](https://www.workist.com/en/erp-integrations/netsuite) · [NetSuite sales order automation (Anchor Group)](https://www.anchorgroup.tech/blog/sales-order-automation-netsuite-features) · [Emails to NetSuite orders blueprint (Versich)](https://versich.com/blog/a-practical-blueprint-for-turning-customer-emails-into-clean-automated-netsuite-orders/) · [ABBYY NetSuite order entry](https://abbyy.com/blog/abbyy-ai-netsuite-order-entry-automation) · [NetSuite Professionals thread](https://archive.netsuiteprofessionals.com/t/33075129/does-netsuite-have-a-feature-for-users-to-upload-a-pdf-and-n)
7. [Document extraction pricing 2026 (imagetotable.ai)](https://imagetotable.ai/blog/ai-document-extraction-pricing-2026) · [Docparser vs Nanonets (ERP Research)](https://erpresearch.com/erp-add-ons/ocr/docparser-vs-nanonets) · [Best purchase order OCR software (Lido)](https://www.lido.app/blog/best-purchase-order-ocr-software)
8. [NetSuite Bill Capture](https://www.netsuite.com/portal/products/erp/financial-management/finance-accounting/accounts-payable-software/invoice-management/invoice-capture.shtml) · [ZoneCapture](https://www.zoneandco.com/zone-apps/zonecapture)
9. [NetSuite Sales Order Import (Oracle)](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N426302.html) · [Import transactions with customer part numbers (Oracle)](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4576567327.html) · [Using external IDs (Oracle)](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_156334828635.html) · [Sales order CSV import errors (Oracle community)](https://community.oracle.com/Netsuite/english/discussion/4245579/errors-with-sales-order-csv-imports)
10. [REST upsert / batch operations (Oracle)](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_0127092747.html) · [NetSuite REST upsert (Workato)](https://docs.workato.com/en/connectors/netsuite-rest/upsert-record-action) · [External ID query error (NetSuite Professionals)](https://archive.netsuiteprofessionals.com/t/23215005/getting-a-400-error-when-using-the-externalid-in-queries-on-)
