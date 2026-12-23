# Public sample documents

Expected values for ten documents published by others. The PDFs belong to their publishers and are not in this
repository. To repeat the measurement, save each one under the name given into `eval/external/docs/`, then run for example

```bash
intakeflow eval -c src/intakeflow/templates/invoice/config.yaml --cases eval/external/cases_invoice.yaml
```

| Save as | Source | SHA-256 starts with |
|---|---|---|
| inv1_parseur_scan.pdf | https://parseur.com/samples/sample-invoice.pdf | 8c449961 |
| inv2_contoso.pdf | https://github.com/Azure-Samples/cognitive-services-REST-api-samples (form recognizer `sample-invoice.pdf`) | c2ce1edc |
| inv3_azure_interior.pdf | https://github.com/invoice-x/invoice2data (`tests/compare/AzureInterior.pdf`) | 0dc29032 |
| inv4_sliced.pdf | slicedinvoices.com, `wordpress-pdf-invoice-plugin-sample.pdf` | c2de358a |
| inv5_slurry.pdf | ruralpayments.org, `Example-invoice-PSF.pdf` | 3de4265f |
| po1_montana.pdf | agr.mt.gov, `Purchase_Order_Sample.pdf` | 12c58854 |
| po2_oracle_dropship.pdf | docs.oracle.com, `Drop_Ship_PO_graphic_sample.pdf` | c555d6f7 |
| po3_sage100.pdf | help-sage100, `POReports.pdf`, page 5 only | 6813140e (whole file), 3c08a8e2 (page 5) |
| ci1_packlistly.pdf | packlistly.com samples, `commercial-invoice.pdf?lang=en` | a30d3aba |
| pl1_packlistly.pdf | packlistly.com samples, `packing-list.pdf?lang=en` | dc0bd984 |

Three labels are judgement calls. The Contoso total is the printed "TOTAL DUE" of $610. The Oracle order shows no buyer name to
label. Line 4 of the Packlistly invoice is priced "N/C", so its unit price has no label.
