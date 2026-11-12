# ERP primer: what it is, what it does, and how IntakeFlow hands data back

This document is the product-side research behind IntakeFlow: what an ERP system is,
which business processes it owns, what "reference data" means in practice, and the
realistic ways an outside system can deliver data into one. It ends with how those
findings shaped the product.

---

## 1. What an ERP is

**ERP (Enterprise Resource Planning)** is the system of record that runs a company's
core operations on one shared database: what the company sells and buys, what it has
in stock, what it is building, what it is owed and what it owes. The defining traits:

- **One source of truth.** Sales, purchasing, inventory, production and accounting read
  and write the same customer, item and price records, so a sales order immediately
  affects inventory allocation, production planning and receivables.
- **Transactions flow through documents.** Business events are recorded as documents
  (quote → sales order → pick/pack → shipment → invoice → payment) that reference
  shared master data and post to the general ledger.
- **Controls.** Credit limits, approval workflows, pricing rules and audit trails live
  in the ERP; anything feeding it must respect them.

Common systems in the US mid-market (the most likely buyers of this product):
Microsoft Dynamics 365 (Business Central; Finance & Operations), Oracle NetSuite,
SAP Business One and S/4HANA, Epicor (Kinetic/Prophet 21), Infor (CloudSuite, SyteLine),
Sage (100/300/X3/Intacct), Acumatica, Odoo, Plex, Global Shop Solutions, JobBOSS/E2,
SYSPRO, IFS, and many vertical or legacy systems (AS/400-based packages are still
common in distribution and manufacturing).

## 2. What an ERP encapsulates (modules)

| Module | What it owns | Documents / data relevant to inbound PDFs |
|---|---|---|
| **Order management (O2C – order to cash)** | Quotes, sales orders, order acknowledgements, backorders, returns (RMA) | **Customer purchase orders → sales orders** (this product's first use case), order changes, cancellations |
| **Procurement (P2P – procure to pay)** | Requisitions, purchase orders to suppliers, receipts | Supplier order acknowledgements, advance ship notices, quotes |
| **Accounts payable** | Vendor invoices, 2-/3-way matching (PO ↔ receipt ↔ invoice), payments | **Vendor invoices → AP vouchers** (second template), credit memos, statements |
| **Accounts receivable** | Customer invoices, cash application, collections | **Remittance advices → cash application**, customer deductions/claims |
| **Inventory & warehouse (WMS)** | Items, lots/serials, locations, transfers, cycle counts | Packing lists, bills of lading, receiving documents, certificates of analysis |
| **Manufacturing / MRP** | Bills of materials, routings, work orders, capacity planning | Customer forecasts and releases against blanket orders, engineering change notices |
| **Logistics / shipping** | Carriers, freight terms, shipments, tracking | Carrier invoices, BOLs, proof-of-delivery documents |
| **Finance / GL** | Chart of accounts, journals, fixed assets, consolidation | Bank statements, expense receipts |
| **CRM (often adjacent)** | Accounts, contacts, opportunities | Buyer contacts discovered on documents |
| **Quality / compliance** | Inspections, nonconformances, certifications | Certificates of conformance, SDS sheets |

Every row in the right-hand column is a document that typically arrives by email as a PDF
and is re-keyed by hand. That is the addressable market for IntakeFlow beyond purchase orders.

## 3. Master (reference) data: what "cross-referencing" really means

Transactions are only accepted by an ERP if every reference resolves to an existing
master record. These are the master-data entities an inbound document must be mapped to:

| Entity | Typical keys | Why matching is hard |
|---|---|---|
| **Customer / vendor** | Customer number, name, tax ID, email domain | Names vary (`ACME`, `Acme Corp.`, `ACME Industries Inc`), parent/child accounts, distributors ordering on behalf of end customers |
| **Ship-to / address** | Ship-to code under the customer | Abbreviations (`St`/`Street`), suites and docks, new job-site addresses that do not exist yet |
| **Item** | Internal item number, **customer part number cross-reference**, **legacy/superseded numbers**, UPC/GTIN, manufacturer part number | Each customer uses their own numbers; items get renumbered; descriptions are free text |
| **Unit of measure** | UOM code + per-item conversions (EA, BX/100, CS/24) | `Box`, `bx`, `BX100`, "case of 24" all need to map to the ERP code, and only some UOMs are valid for a given item |
| **Price** | Price lists, customer contract prices, quantity breaks, promotions | The PO price is the customer's expectation; the ERP price is the seller's. Mismatches must be caught, not silently accepted |
| **Terms** | Payment terms, freight terms (prepaid, collect, third-party), carriers | Third-party freight needs a carrier account number or the shipment bills the wrong party |
| **Tax** | Exemption certificates, jurisdictions | Usually computed by the ERP, but exemption status matters |

**Where the reference data lives and how we get it.** Clients can almost always produce
one of: scheduled CSV/Excel exports (every ERP can do this), read-only SQL access to an
on-premise database or reporting replica, or a REST/OData API. IntakeFlow supports all
three per table (`source: csv | xlsx | sql | http`) and refreshes on a schedule, so the
product does not need write access to the ERP to validate data.

## 4. How data can be handed back to an ERP

From least to most integration effort:

1. **Flat-file import (CSV/TXT/XLSX) into a watched folder or via an import tool.**
   Almost every ERP has a sales-order / AP-invoice import: a scheduled job or import
   utility that picks up delimited files from a folder or SFTP location. Examples:
   NetSuite CSV Import Assistant and saved imports, Business Central configuration
   packages / XMLports, Dynamics 365 F&O Data Management Framework (data entities),
   Epicor DMT, Sage import templates, Acumatica import scenarios, Odoo CSV import, and
   bespoke "order import" programs on legacy systems. **This is what the job post asks
   for and is IntakeFlow's default output**, because it needs no ERP-side development,
   preserves all ERP business rules (pricing, credit holds) at import time, and the
   client's IT team already knows how to run it.
2. **ERP APIs (REST, SOAP, OData, RPC).** NetSuite SuiteTalk REST/SOAP and RESTlets,
   SAP OData services / BAPIs, Business Central and Dynamics 365 OData APIs, Epicor and
   Acumatica REST, Odoo XML-RPC/JSON-RPC, QuickBooks Online API. Real-time and gives
   immediate validation feedback (the order number comes back), but each ERP needs its
   own connector and credentials with write permissions. IntakeFlow's `webhook`
   destination posts the structured document as JSON to a small client- or partner-built
   endpoint (or an iPaaS such as Boomi, Celigo, MuleSoft, Workato, Make, Power Automate),
   which is the practical bridge to these APIs without writing per-ERP code up front.
3. **EDI (ANSI X12 850 purchase order, 855 acknowledgement, 856 ship notice, 810
   invoice; EDIFACT ORDERS/INVOIC).** Larger trading partners already send EDI; the PDF
   senders are usually the long tail that cannot. Clients with an EDI translator can
   ingest our output as if it were an inbound 850, which keeps one order-entry path.
   A future output format (see roadmap) is generating X12 850 documents from the
   extracted data.
4. **Direct database writes / RPA.** Writing into ERP tables bypasses business logic and
   voids support; screen-scraping RPA is brittle. IntakeFlow deliberately does not do either.

**What comes back from the ERP** (closing the loop): after import, the ERP assigns a
sales-order number, applies pricing and credit checks and can send an order
acknowledgement. Reading the ERP's import log or a confirmation export lets IntakeFlow
mark jobs as "imported" vs "import failed", which is on the roadmap.

## 5. How this shaped the product

| Finding | Product decision |
|---|---|
| Every ERP accepts flat files, file formats differ wildly | Output is a declarative column mapping per tenant (`outputs:`), with layouts for the three common shapes (line-per-row, header/detail records, header-only), date/number formats, value maps, truncation, CSV dialect options, and atomic writes so folder watchers never read partial files |
| Master data is the hard part, and differs per client | Matching is configuration, not code: ordered strategies per entity with weighted keys (exact / normalized code / fuzzy name / address / numeric), scoping (customer part numbers are per customer), enrichment lookups (price lists, UOM conversions), and an AI tie-break only for genuinely ambiguous cases |
| Pricing, UOM and terms errors are costly | Built-in rule types for price tolerance against contract/list prices, extension and total checks, valid-UOM-per-item, duplicate PO detection, freight-terms consistency, plus a sandboxed expression rule for anything else |
| ERPs keep their own controls | We validate and flag, then hand off through the ERP's own import so its credit and pricing rules still apply |
| Same pattern across O2C, P2P, AP, AR | Document types and fields are configuration, so the same engine serves purchase orders, vendor invoices, remittances, packing lists, etc. Two templates ship: `purchase_order` and `invoice` |
| Clients won't grant write access to the ERP for a trial | Reference data is read from exports / read-only connections; delivery is a folder, SFTP or webhook |

## 6. Roadmap items that came out of this research

- ERP-specific output presets (NetSuite CSV import, Business Central config package,
  D365 F&O data entity, Epicor DMT, Acumatica, Odoo) to cut onboarding time further.
- X12 850 / 810 output for clients with an EDI translator.
- Import-result feedback: watch the ERP's import log/error folder and update job status.
- Order acknowledgement emails back to the buyer with the ERP order number.
- Learning loop: when reps correct a match (e.g. a new customer part number), offer to
  add it to a cross-reference table so it matches deterministically next time.
