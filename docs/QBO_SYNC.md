# Optional QuickBooks Online reporting adapter

The dashboard has two independent ingestion routes: normalized accounting exports, and a locally initiated QuickBooks Online (QBO) Reports API read. The latter retrieves a Profit and Loss and Balance Sheet per configured entity and month, validates provider metadata and accounting identities, then writes the **same canonical snapshot CSV** used by the dashboard. It is not an invoice, payment, journal, transaction-level ledger, or reconciliation API. Nothing is posted remotely.

## Start with an offline acceptance test

From the repository root, with Python and no additional dependencies:

```bash
python -B -m unittest discover -s tests -p test_qbo_sync.py -v
python qbo_mock_demo.py --output private/qbo-snapshot.csv --start 2026-01 --end 2026-03
python finance_kpi.py load-snapshot --db private/kpi.sqlite3 --snapshot private/qbo-snapshot.csv --source sync
```

The demo creates fictitious report figures at runtime using a deterministic seed, then sends actual HTTP GET requests to a temporary loopback server. Three months produce six report requests and 42 metric rows; the P&L and balance-sheet identities are checked before output. No real Intuit authentication, credentials, company data, or live API is involved. Keep generated snapshots and databases local/private.

## Authorized customer setup (requires external confirmation and sandbox calibration)

1. In your organization's approved Intuit developer app, establish authorized OAuth 2.0 for an explicitly selected sandbox company. Use your own OAuth client, callback, state verification, secret storage, and refresh process. The QuickBooks accounting scope is `com.intuit.quickbooks.accounting`, which permits **reads and writes** at the provider level; this implementation exposes only the Reports GET calls and never uses any write operation. It does not provision, initiate, or refresh your OAuth flow. Supply a current access token from your own secure token manager in the process environment; obtain a renewed token outside this tool when it expires. Do not include tokens or realm identifiers in CLI arguments, source code, reports, logs, screenshots or Git.
2. Copy `config/qbo_sync.example.json` into a private directory and replace the synthetic entity alias with a non-identifying local alias. Set the expected currency, named environment variables referencing the authorized realm and token, and a report mapping profile. The named environment variables must contain the corresponding secret values at runtime. Set `environment` to `sandbox` for testing; `production` is accepted only for a separately authorized live realm and approved mapping. The endpoint is selected internally, with no arbitrary host flag.
3. In an authorized company, compare sample provider responses and accounting user-interface reports for the **same calendar month**, accrual basis, unfiltered company scope, same unscaled currency and single total column. Configure expected accounting standard, column titles, allowed top-section groups and selectors. The supplied example is a fictional report shape, not a universal QBO account taxonomy or proof that all live company schemas match.
4. Validate at least several closed months, including a no-activity account group, negative values, a loss month, opening balances, and material balance-sheet and P&L accounts. Compare every selected total to source books and retain signed reviewer evidence privately. Balance Sheet is a point-in-time month-end value; do not sum its balances across periods. The API may return fiscal-to-date/opening-period metadata for a Balance Sheet despite a month-end request. This adapter intentionally rejects mismatched start/end header dates rather than silently assume meaning. Calibrate live/sandbox behavior before relying on it; if the schema differs, revise and independently test the contract before enabling it. 
5. Invoke a read explicitly:

```bash
python qbo_sync.py sync --config private/qbo-config.json --start 2026-01 --end 2026-03 --output private/qbo-snapshot.csv --confirm-read
python finance_kpi.py load-snapshot --db private/kpi.sqlite3 --snapshot private/qbo-snapshot.csv --source sync
```

This reads only approved entities and selected calendar months. No concurrent scheduler, webhooks, background token renewal, live test, or deployed app is included. Local credentials are not saved by this adapter. Ensure the caller protects environment variables, its private directory and resulting financial DB.

## Mapping contract

Each profile defines the report's expected accounting standard and column titles, allowed top group tokens, and one unique selector per metric. A selector has a sequence of section tokens (`group:...` for stable provider group names, or `header:...` if a provider section lacks a group), the source row type (`summary` or `data`), exact label, absence behavior and optional review reason. Inspect private authorized reports to choose precise selectors. Avoid duplicate paths/labels. Explicitly retain the mapping version alongside review evidence.

Required output columns: `entity,period,currency,basis,metric,value,source_ref`. Exactly one row per metric per entity/month, `YYYY-MM`, `ACCRUAL`, supported two-decimal ISO currency and exact signed decimal with at most two fractional digits. No forced positive expenses, parentheses parsing, scaling, or inferred totals. Metrics:

- Profit and Loss: revenue, cogs, opex, other_income, other_expense, net_income.
- Balance Sheet: cash, ar, ap, current_assets, current_liabilities, total_assets, total_liabilities, total_equity.

Controls: revenue − cogs − opex + other_income − other_expense = net_income; total_assets = total_liabilities + total_equity. Revenue, expenses, assets and liabilities retain natural report presentation, including legitimate negative credits and contra balances. Verify group definitions: “cash” may require a different reviewed source than bank-account totals. These identities alone cannot prove the books are correct.

Missing required totals fail closed by default. For eligible optional categories only, a reviewer may configure `zero_if_section_absent` with an explicit non-empty reason after verifying the complete absence of that section means zero activity. That rule cannot substitute for a missing summary within an existing group, a moved group, or an absent parent. The report completeness flags, mapping and both statement identities still must pass. No silent estimates. Provider-generated timestamp, local alias, report name, selector fingerprint and reported-total/data or approved-absent-zero lineage are written to source_ref; no realm ID, token, or account names are written to provenance.

## Integrity, refresh and limits

- Exact response reproduction is idempotent; a changed timestamp or mapping changes lineage. Different output requires `--replace-output` and loading changed data requires the model's separate explicit `--replace` approval. Review and keep necessary prior evidence. 
- One monthly report pair per entity per period, limited to 24 months and six entities per invocation. Sequential bounded GET with timeout, capped response and row sizes. Retry transient transport and service errors only; HTTP 429 waits at least 60 seconds, with bounded retry count. No redirects or proxies accepted.
- All selected reports are parsed and reconciled before atomic CSV creation/replacement. A later failed report leaves the previous snapshot alone. Report generation times may differ: the two reports are not a provider-side atomic transaction. Use closed/stable periods and verify source-books tie-out.
- QBO report responses are nested rather than transaction pages. High-volume report truncation, unknown columns/units/scope, duplicate groups/keys, malformed rows, changed headers, missing totals and any no-data flag fail closed. Reports with unusual schemas may be rejected even when legitimate; review and extend deliberately. Narrow the reporting interval or use the validated export route for large/unsupported reporting shapes.
- The adapter sends no source data to other services, uses no live credential during tests, never performs a QBO mutation, and has not been validated against an actual Intuit sandbox or production realm. The local synthetic wire fixture is evidence of HTTP/query/validation behavior, not live provider certification. Other accounting platforms require independently reviewed adapters.

## Official specification references

- [Intuit: Run reports](https://static.developer.intuit.com/output_html/qbo/docs/workflows/run-reports.html): nested headers/columns/rows, reports, scope, and response format.
- [Intuit: Profit and Loss](https://developer.intuit.com/app/developer/qbo/docs/api/accounting/most-commonly-used/profitandloss) and [Balance Sheet](https://developer.intuit.com/app/developer/qbo/docs/api/accounting/report-entities/balancesheet): endpoint-specific parameter references; verify current response shape using approved sandbox data.
- [Intuit: OAuth 2.0](https://static.developer.intuit.com/output_html/qbo/docs/develop/authentication-and-authorization/oauth-2.0.html) and [scope definitions](https://static.developer.intuit.com/output_html/qbo/docs/learn/scopes.html).
- [Intuit: REST API features](https://static.developer.intuit.com/output_html/qbo/docs/learn/rest-api-features.html), [minor versions](https://static.developer.intuit.com/output_html/qbo/docs/learn/explore-the-quickbooks-online-api/minor-versions.html), [limits and throttles](https://static.developer.intuit.com/output_html/qbo/docs/learn/limits-and-throttles.html).
