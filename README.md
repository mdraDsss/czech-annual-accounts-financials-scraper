# Czech Annual Accounts & ARES Financials Scraper

[![Apify Actor](https://img.shields.io/badge/Apify-Actor-00B4D8?style=flat-square)](https://apify.com/signalcraft_hq)

Extract structured Czech company financial statements (**Rozvaha** balance sheet and **Vykaz zisku a ztraty** income statement) directly from the official Ministry of Justice **Sbirka listin** (`or.justice.cz`), enriched with **ARES** (`ares.gov.cz`) firmographics, VAT/DIC, NACE codes, YoY growth, and a 0-100 B2B financial health score.

Search by **8-digit ICO numbers** or **Czech company names** with pure-HTTP speed, zero headless browsers, and zero API keys required.

## Live Sample Output & Benchmark

Real output extracted from JetBrains s.r.o. (`ICO 26502275`, FY 2025) in ~6 seconds using 256 MB RAM (~$0.002 compute):

```json
{
  "country": "CZ",
  "ico": "26502275",
  "companyName": "JetBrains s.r.o.",
  "dic": "CZ26502275",
  "legalFormCode": "112",
  "nacePrimary": "62010",
  "fiscalYear": 2025,
  "filingDate": "30.06.2026",
  "currency": "CZK",
  "reportedUnit": "thousands_czk",
  "unitsNormalizedToWholeCzk": true,
  "parseStatus": "parsed_complete",
  "netTurnover": 16008200000,
  "operatingProfit": 750596000,
  "ebitdaApprox": 914513000,
  "profitBeforeTax": -324882000,
  "netProfit": -314874000,
  "totalAssets": 19469677000,
  "fixedAssets": 2298537000,
  "currentAssets": 12394559000,
  "cashAndBank": 1444159000,
  "equity": 1974398000,
  "totalLiabilities": 5151296000,
  "operatingMarginPct": 4.69,
  "netProfitMarginPct": -1.97,
  "equityRatioPct": 10.14,
  "currentRatio": 2.41,
  "yoyRevenueGrowthPct": 6.26,
  "financialHealthScore": 71,
  "financialHealthGrade": "B",
  "balanceChecks": {
    "assetsEqualLiabilitiesAndEquity": true,
    "netProfitMatchesBalanceSheet": true
  }
}
```

## Traditional Manual / Browser Lookups vs. This Actor

| Feature | Traditional Browser / ICO-Only Tools | This Actor |
| :--- | :--- | :--- |
| **Input Flexibility** | Requires exact 8-digit ICO only | Supports both ICO numbers and live ARES company name search |
| **Firmographic Enrichment** | Separate registry lookup needed | Auto-enriches DIC/VAT, NACE, legal form, address, insolvency flag |
| **Financial Health Analytics** | Raw lines only | Computes EBITDA approx, margins, Current Ratio, YoY growth, 0-100 Score |
| **Execution Speed & Cost** | Slow browser rendering, high compute | Pure-HTTP async Python (no Chromium, no proxy required) |
| **Scheduled Monitoring** | Re-scrapes duplicate filings | Built-in `onlyNew` Key-Value Store deduplication by `(ICO, documentId)` |

## Extracted Data Fields

- **ARES Identity & Compliance**: `ico`, `companyName`, `dic`, `legalFormCode`, `incorporationDate`, `nacePrimary`, `naceCodes`, `address`, `city`, `postalCode`, `vatStatus`, `insolvencyStatus`.
- **Balance Sheet (Rozvaha)**: `totalAssets`, `fixedAssets`, `currentAssets`, `cashAndBank`, `equity`, `shareCapital`, `totalLiabilities`, `longTermLiabilities`, `shortTermLiabilities`.
- **Income Statement (P&L)**: `netTurnover`, `revenueProductsAndServices`, `revenueGoods`, `personnelCosts`, `depreciationAndAmortization`, `operatingProfit`, `ebitdaApprox`, `profitBeforeTax`, `netProfit`.
- **Prior Period & Audit Checks**: `previousYear` comparison block plus automated `balanceChecks` (`assetsEqualLiabilitiesAndEquity` and `netProfitMatchesBalanceSheet`).
- **Source Provenance**: Direct `sbirkaListinUrl`, `documentDetailUrl`, and official `pdfUrl`.

## Quick Start (1-Click, API, n8n, MCP)

1. Click **Start** immediately with the prefilled example (`26502275`) to test a full live extraction in under 15 seconds.
2. Or pass a mix of `companyIds` and `companyNames` via Apify API, n8n, Make, or any MCP client (Claude, Cursor, ChatGPT):

```json
{
  "companyIds": ["26502275", "27082440"],
  "companyNames": ["Skoda Auto"],
  "maxCompaniesPerName": 1,
  "yearsPerCompany": 2,
  "convertUnitsToCzk": true,
  "onlyNew": false
}
```

## Transparent Pay-Per-Event Pricing

You pay only for delivered dataset rows (`typical run = delivered statements x $0.012`, or **$12.00 per 1,000 annual account statements**). Unknown ICOs, companies with no filings, and filtered-out rows are never charged.

## Known Limitations & Edge Cases

- **Scanned-Image PDFs**: Some smaller Czech SMEs upload scanned paper PDFs without a digital text layer. The Actor does not run slow OCR; instead it flags `parseStatus: "scanned_pdf_link_only"` and still delivers complete ARES firmographics plus the direct official `pdfUrl`. Set `includeOnlyParsed: true` if you prefer to omit unparsed rows from your dataset.
- **Oversized Consolidated Annual Reports**: Certain large public groups bundle 300+ page glossy annual reports (50+ MB). The `maxPdfSizeMb` guard (default `25 MB`) prevents timeouts while returning ARES data and the direct `pdfUrl`.
- **IFRS Custom Layouts**: Entities filing non-statutory IFRS formats may return partial lines or `unstructured_or_ifrs_link_only`. Missing figures are always returned as `null` and never estimated.

## Maintenance & Support

Maintained by **SignalCraft HQ**. Breaking site changes on `ares.gov.cz` or `or.justice.cz` are patched within 24-48h. Open an issue in Apify Console for custom fields, additional accounting lines, or integration requests.
