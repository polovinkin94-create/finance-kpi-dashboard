# Finance KPI Dashboard

**Verification:** 35/35 local automated tests passed; the initial private GitHub Actions workflow completed successfully. Check Actions for the current workflow status.

[Design & code walkthrough](docs/PROJECT_GUIDE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Public-filing validation](docs/PUBLIC_VALIDATION.md)

An export-based and read-only reporting API analytics reference project for finance teams. It turns normalized monthly accounting reports or detailed account exports into a validated SQLite monthly model, then serves an interactive KPI dashboard locally.

**Local preview only. No accounting posting, public deployment, committed financial records, live credentials or claim of audited figures.** Demo amounts are invented on demand and remain in local untracked files.

## Install and start (release candidate 1.0.0)

Supported Python: **3.11–3.12**; no runtime third-party dependencies. Install the wheel from an approved release archive, or build one from the source as described in [developer release and backup notes](docs/DEVELOPER.md). No package has been published to a registry.

Create an isolated virtual environment, activate it (PowerShell: ` .venv\Scripts\Activate.ps1`; macOS/Linux: `source .venv/bin/activate`), then install the local artifact:

```bash
python -m venv .venv
# Activate the environment before the next commands.
python -m pip install --no-index --no-deps /path/to/finance_kpi_dashboard-1.0.0-py3-none-any.whl
finance-kpi --version
finance-kpi --help
```

Run from a separate **private** working directory, not the source checkout:

```bash
# Make a private working folder first.
finance-kpi-demo --out export-input --rows 120000
finance-kpi load-export --db model.db --detail export-input/detail.csv --mapping export-input/mappings.csv --control export-input/control.csv
finance-kpi serve --db model.db --port 8765
```

The generator and QBO mock produce complete, locally generated CSV schema examples. For real data, normalize exports against independent reports or configure the separately authorized QBO report adapter with the reviewed mapping profile; no native generic vendor export adapter or live provider certification.

Existing direct-script commands below also work from a source checkout.

## Two ingestion routes, one warehouse

| | Accounting export route | Read-only software report route |
|---|---|---|
| Starting point | Normalized GL statement detail plus independent monthly report controls, or a completed monthly snapshot | Authorized QuickBooks Online Profit and Loss and Balance Sheet report GET requests |
| Processing | Stream detail in batches, map accounts and record kinds, aggregate using SQL, independently tie every metric to report controls | Validate provider metadata, reviewed row selectors, complete report totals and statement identities |
| Output | One canonical accrual snapshot per entity/month, optional supporting mapped details | The same canonical snapshot CSV with provider report and selector provenance; no transaction detail |
| Protection | Complete populations, exact-cent SQL arithmetic, unique detail and ending balances, source tie-out | Customer-owned OAuth, explicit read confirmation, bounded request handling, no provider writes |
| Dashboard | Same KPIs and trends, with query-backed detail pagination | Same KPIs and trends, report-level provenance only |

A single local model prevents export and sync results from being added together for the same reporting scope.

## Quick start: offline export demo

Requires Python 3.11–3.12; no third-party packages. Run from the repository root. Use a private local directory outside any public Git repository for generated research.

```bash
mkdir -p private
python generate_demo.py --out private/export-input --rows 120000
python finance_kpi.py load-export --db private/kpi.sqlite3 --detail private/export-input/detail.csv --mapping private/export-input/mappings.csv --control private/export-input/control.csv
python finance_kpi.py serve --db private/kpi.sqlite3 --port 8765
```

Open **http://127.0.0.1:8765** in a browser. The server binds to loopback only and accepts read-only queries. It does not expose an external website.

Select an entity and month to review revenue, cost of revenue, gross and net profit, gross and net margin, operating expenses, cash, receivables/payables and current ratio. Inspect the KPI cards to see the source reference and, for the detail-extract route, the paginated contributing records. Trends retain missing months as gaps. The **Hide amounts** button masks monetary displays and absolute charts for presentation; ratio and percentage views remain visible. This is a display control, not a security boundary around the underlying local data.

The synthetic generator produces fictional detail and separately calculates a report-control snapshot. It draws illustrative ending balances at a scale comparable to monthly activity and balances equity, but does not simulate a cash or retained-earnings rollforward. In actual work, the independent report-control file must come from the reviewed source accounting reports; the synthetic model is not an independent real-company audit.

### Alternative export: monthly P&L/BS report snapshots

If only normalized report totals are available, the same canonical snapshot can be loaded without detail:

```bash
python finance_kpi.py load-snapshot --db private/report-only.sqlite3 --snapshot private/export-input/control.csv --source export
```

This provides report-level KPI visibility but not account/transaction drilldown. A company's raw spreadsheet or vendor export needs an explicitly reviewed normalization step. The tool does not claim direct compatibility with every QuickBooks, NetSuite, Xero, Sage or other accounting export layout.

## Offline software-sync demonstration (QBO)

```bash
python qbo_mock_demo.py --output private/qbo-snapshot.csv --start 2026-01 --end 2026-03
python finance_kpi.py load-snapshot --db private/qbo-kpi.sqlite3 --snapshot private/qbo-snapshot.csv --source sync
python finance_kpi.py serve --db private/qbo-kpi.sqlite3 --port 8765
```

The mock demonstrates the **actual HTTP read adapter** against a local synthetic QBO-like Reports API response and validates its canonical output through the same warehouse. No real company or token is used.

For a separately authorized QBO company, use your own configured OAuth client and secure token manager, calibrate its sandbox report mappings, then explicitly initiate report reads. The adapter does not automatically provision OAuth, create a background synchronization service, renew credentials, or perform live postings. Intuit's accounting OAuth scope is broader than read-only; this tool exposes only report GET operations. See [QBO report adapter and customer setup](docs/QBO_SYNC.md) for the actual invocation, configuration, provider limitations and official references. The tested loopback acceptance fixture is not evidence of live Intuit provider compatibility.

## Canonical snapshot contract

Exact CSV header:

```text
entity,period,currency,basis,metric,value,source_ref
```

- Entity: non-identifying local alias; ASCII letters/digits, underscore or hyphen, maximum 64 characters.
- Period: calendar month `YYYY-MM`; basis: `ACCRUAL`.
- Currency: supported ISO 4217 two-decimal currency code; USD, EUR, GBP, CAD, AUD and other named currencies in the model. Unsupported codes or precision fail closed.
- Metric: one row for each required metric per entity and month. No missing values, duplicate metrics or mixed currencies in a scope.
- Value: exact signed decimal text with at most two fractional digits; legitimate negative balances retain their sign. Positive natural presentation for ordinary revenue, expense, assets, liabilities and equity. No binary-float accounting calculations.
- Source reference: printable, nonempty local reference to the report or reviewed source; never put passwords, tokens, customer names or bank-account numbers in a shareable file.

| Monthly flows | Month-end balances |
|---|---|
| revenue, cogs, opex, other_income, other_expense, net_income | cash, ar, ap, current_assets, current_liabilities, total_assets, total_liabilities, total_equity |

The model checks:
- Revenue − COGS − OPEX + other income − other expense = net income.
- Total assets = total liabilities + total equity.
- Detail-derived values tie exactly to every independently supplied report-control metric.

Balancing identities do not certify the underlying books or the correctness of judgment-based classifications. Month-end cash, receivables, payables, assets and liabilities are ending snapshots, not additive movement totals across time.

## Normalized detail & mapping contract

Detailed input CSV:

```text
entity,period,currency,basis,record_id,record_kind,account_code,value,source_ref
```

- `FLOW` rows are signed debit-minus-credit period postings for P&L accounts only; no full-journal balance claim is made from a P&L slice.
- `ENDING` rows are one signed debit-minus-credit ending balance per account per month, not transactional movements.
- A stable record ID is unique in each scope. Every required category must be represented, using an explicit zero row if a source report confirms zero activity.
- A separate mapping CSV declares the category and natural sign:

```text
account_code,record_kind,category,natural_sign
```

Allowed flow categories: REVENUE, COGS, OPEX, OTHER_INCOME, OTHER_EXPENSE. Allowed ending categories: CASH, AR, OTHER_CURRENT_ASSETS, NONCURRENT_ASSETS, AP, OTHER_CURRENT_LIABILITIES, NONCURRENT_LIABILITIES, EQUITY. Sign conversions are validated against statement category. Overlapping subtotal rows must not be imported as detail; use non-overlapping components and let SQL produce the total metrics. The report-control CSV follows the canonical snapshot contract.

## Provenance and replacement

Each entity/month is a complete atomic scope, with one reporting currency and accrual basis. The model stores source kind, canonical metric values and references, a content/lineage digest, and warehouse ingestion time.

- An exact semantic replay retains the existing scope and ingestion timestamp.
- Conflicting content, different lineage or a different source path fails the **whole load** by default.
- After independently reviewing the change, use `--replace` on the appropriate ingestion command to atomically replace conflicting scopes. Old details and metric rows are removed with the old scope, so an export cannot be double-counted with a same-period sync.
- A fresh provider report timestamp may change provenance even if amounts are unchanged. Review that difference and explicitly approve replacement when appropriate.
- The dashboard shows when the warehouse stored the data. This is not necessarily the report-generation timestamp, current bank balance or proof of automatic ongoing sync. Review the underlying source reference for provider lineage.
- Different currencies are kept separate; comparisons and trend series never aggregate across entity/currency boundaries. A period with another reporting currency is a gap rather than a fabricated conversion.

Store historical evidence and backups in a private approved location before replacing a scope. The digest protects replay semantics; it is not an authenticated audit log.

## Queries, performance and benchmark

The pipeline stages detail rows in SQLite in bounded batches. An indexed SQL GROUP BY materializes category totals by entity/month; statement metrics are independently tied against the report controls, then written to a monthly metric table. The detail source is retained for indexed drilldown. Scope and metric primary keys support indexed entity/period-range queries; an additional detail scope/category index supports drilldown. UI requests query the materialized monthly table rather than rescanning the full ledger history.

```bash
python benchmark.py --out private/benchmark --rows 120000 --queries 50
python finance_kpi.py explain --db private/benchmark/model.db
```

Benchmark reports record counts, scope count, wall-clock generation/ingestion timings, median dashboard query time, database size and actual SQLite query plan. It prints no transaction or KPI amounts. An independent local scale test generated and reconciled 1,000,208 fictional detail rows across 26 monthly scopes. A single-machine run ingested them in 17.478 seconds and measured a 0.686 ms median across 100 indexed dashboard-model queries. This is a test result, not an SLA; timing depends on disk, CPU, SQLite and source dimensions. Reproduce with `python benchmark.py --out private/benchmark-million --rows 1000000 --queries 100`. A single-machine SQLite design is not a distributed production warehouse. For much larger or concurrent workloads, partition by entity/date and adapt the normalized model to an independently tested database.

## Metric definitions and limitations

- Gross profit = revenue − COGS; gross and net margins divide by revenue only when revenue is positive.
- Current ratio divides current assets by current liabilities only when the denominator is positive.
- Month-over-month and year-over-year growth require an actual comparable month with the same entity, currency, and basis, and a positive prior denominator. Otherwise the result is unavailable rather than assumed zero.
- MRR, ARR, churn, renewal rates, detailed aging, budget attainment and cash forecasts require contract/subscription, invoice due date, budget or cash-flow data with their own source contracts. The model does not infer them from monthly statements.
- No FX conversion, consolidation, tax, custom financial reporting calendar, financial advice, audit conclusion, automated live sync, or ERP posting. Actual vendor source normalization and mapping, access rights, accounting policy and source agreement must be established separately.

## Tests and local security

```bash
python -B -m unittest discover -s tests -v
```

Regression coverage includes missing/duplicate scopes, signed balances, identity and exact-cent failures, missing account mappings, duplicate ending records, tampered source values and lineage, atomic replacement, currency/time gaps, undefined ratios, indexed queries, HTTP read-only behavior, CLI ingestion and synthetic QBO report handling.

Never commit generated reports, accounting data or private model databases. Keep credentials in an approved local secret manager; demonstration runs require none. The dashboard has no authentication because it is bound to the originating machine's loopback only. Do not expose it through a tunnel or public host without a separately designed and tested authentication/privacy layer.

**Version 1.0.0 · Standard-library Python, SQLite, local browser dashboard**
