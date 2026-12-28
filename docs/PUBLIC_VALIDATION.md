# Public-filing control validation

**Scope:** Independently reproducible statement-level spot checks against public reported financial facts, separate from fictional end-to-end workflow tests. No issuer ledger, transaction data, credentials or financial amounts are included in this repository.

Source: [Cloudflare, Inc., Form 10-Q, accession 0001477333-26-000061](https://www.sec.gov/Archives/edgar/data/1477333/000147733326000061/cloud-20260930.htm), [EDGAR filing index](https://www.sec.gov/Archives/edgar/data/1477333/000147733326000061/0001477333-26-000061-index.htm). Read Part I, Item 1, unaudited condensed consolidated balance sheets and statements of operations, and Item 2 percentage-of-revenue presentation. The reporting basis is U.S. GAAP and the statements are consolidated. The source tables present monetary facts in thousands of USD, with separate per-share and equity-share disclosures not used in these checks.

Period discipline: the four P&L columns cover the three and nine months ended September 30, 2026 and 2025, respectively. Balance-sheet columns are ending instants September 30, 2026 and December 31, 2025. These are **not monthly GL flows or monthly trial balances**. No quarterly flows were divided into months, and no artificial journals or control extracts were created.

## Results

An independent local calculation, using manually transcribed published line items and separately reported subtotals/totals, ran **52/52 assertions successfully** across this project pair:

- 32 P&L assertions: four columns, each checking expense component summation, gross profit, operating result, non-operating result, pretax result, net result, published whole-percent gross margin, and the chart toolkit's operating-level statement aggregation.
- 14 balance-sheet assertions: two ending dates, each checking current assets, assets, current liabilities, liabilities, equity, the accounting equation and the chart toolkit's aggregate balance-sheet control.
- Six direct KPI helper assertions: matching-quarter complete metric and statement-identity check, reported rounded gross margin, net margin and current ratio (independently calculated), and two deliberately altered total rejection cases.

The 52 checks include the direct code-helper checks above, not 52 independent records or live vendor transactions. Source values and amounts produced by calculations remain private. This is not an audit or a SaaS benchmarking dataset, and it does not imply any affiliation or real-company deployment.

## Reproduce locally

1. Open the linked filing. Manually transcribe the financial statement line items and their separately reported subtotals into an untracked local worksheet. Respect signs, column periods and the source units. Include total current assets, total assets, total current liabilities, total liabilities, stockholders' equity and total liabilities and equity. Never include monetary facts in a shared source archive.
2. On each P&L column, independently sum sales and marketing, research and development, general and administrative, and restructuring expenses; compare to reported total operating expenses. Subtract reported cost of revenue from revenue and compare to gross profit; subtract total operating expenses and compare to operating income/loss. Compute interest income less interest expense plus signed other non-operating result; compare to the disclosed net non-operating total. Add to operating result, compare pretax result, subtract income tax provision and compare net result. Compute gross margin and compare to the filing's whole-percent presentation.
3. On each balance-sheet column, sum non-overlapping current components and add noncurrent components. Compare to published subtotals and totals. Sum equity components, including signed accumulated deficit and other comprehensive income/loss; compare to reported equity. Confirm total assets equal liabilities plus equity.
4. For code-helper arithmetic, convert monetary facts from the source thousands-of-USD units to integer cents before using the model. Run the helper checks described below directly, without attempting to load any quarterly flows into the monthly dashboard.
5. Separately run the documented fictional install smoke and unit tests. A successful public-filing spot check does not replace independent customer source exports, controls or review evidence.

## Dashboard interpretation

For the directly tested complete metric dictionary, use the 2026 three-month P&L column and September 30, 2026 ending balance sheet. Map revenue, cost of revenue and total operating expenses to revenue/cogs/opex. Map interest income plus positive other non-operating result to other_income, and interest expense plus negative other non-operating result and the reported income tax provision to other_expense, using natural positive expense presentation. Map reported net result to net_income. Do not omit taxes or count operating cost components a second time. Map cash and cash equivalents (not restricted cash or marketable securities), net receivables, payables, current assets/liabilities and total assets/liabilities/equity from the matching ending balance sheet. This is a bounded aggregate mapping; the schema combines taxes in other_expense and does not separately report pre-tax earnings.

Call `finance_kpi.check_metrics` directly with that complete integer-cent dictionary. Call `finance_kpi._point` with a clearly quarterly label outside the warehouse to verify gross and net margins and current ratio. Independently calculate ratios from the published facts and compare at the helper's rounding precision; for gross margin also compare to the reported percentage. Deliberately change reported net income and total equity separately by one original report unit and confirm each modified dictionary fails the identity check.

The monthly import contract requires independently supported monthly flows and ending balances, with no missing required metrics. Public quarterly consolidated statements were unsuitable for that import and **no real monthly warehouse or API ingestion was performed**. No cash flow, recognized revenue schedule, ARR/MRR, churn, AR aging or tax schedules were inferred. The QBO mock is a synthetic HTTP test only. This source demonstrates why contract assets and deferred revenue (ASC 606), restricted cash, lease balances (ASC 842), stock-based compensation (ASC 718) and income taxes (ASC 740) must be classified explicitly; none is a separate automated accounting schedule in the dashboard.
