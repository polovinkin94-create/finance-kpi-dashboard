# Finance KPI Dashboard | Design and code walkthrough

[Project overview and quick start](../README.md) · [Contributing](../CONTRIBUTING.md) · [Security and private data](../SECURITY.md)

## Business problem

Give finance teams a reliable monthly analysis layer whether their accounting source supports API report retrieval or only export files. Keep financial definitions, source provenance and controls consistent across both paths. Separate flow metrics from ending balances and make reported values traceable.

## System design

```mermaid
flowchart TD
  A["Normalized accounting export detail + report controls + mapping"] --> B["Batch staging + SQL aggregation"]
  Q["Authorized QuickBooks Reports API GETs"] --> C["Strict P&L and Balance Sheet report normalization"]
  B --> D["Canonical monthly snapshot and tie-out"]
  C --> D
  D --> E["Atomic entity / month data model"]
  E --> F["Indexed SQLite monthly metric / detail tables"]
  F --> G["Read-only local query endpoints"]
  G --> H["Interactive dashboard and source drilldown"]
  D -->|Invalid or conflicting| I["Reject / explicit review"]
```

The diagram shows implemented local data flows, not a claim that all external actions are connected. Export and report-source workflows run locally. API transport is GET-only, tested against loopback fictional reports, not live Intuit; no live integration, writeback, consolidated FX or production performance claim.

## Code map

| File or directory | Responsibility |
| --- | --- |
| [finance_kpi.py](../finance_kpi.py) | Normalized schemas, integer-cent validation, SQL tables/staging/aggregation, scope fingerprints, conflict checks, as-of queries and drilldown. |
| [generate_demo.py](../generate_demo.py) | Fictional export detail, matching report-control snapshots and mapping generation. |
| [benchmark.py](../benchmark.py) | Reproducible data volume, ingestion timing and indexed query-plan measurement. |
| [qbo_sync.py](../qbo_sync.py) | Configurable QuickBooks Online Reports API transport, report/header/selector validation, canonical snapshot output. |
| [config/qbo_sync.example.json](../config/qbo_sync.example.json) | Fictional private setup template for report identities and selector paths. |
| [qbo_mock_demo.py](../qbo_mock_demo.py) | Actual loopback test server and fictional report payloads. |
| [dashboard_server.py](../dashboard_server.py) | Read-only loopback HTTP endpoints, response safety and static assets. |
| [web/index.html](../web/index.html) | Accessible dashboard structure and controls. |
| [web/dashboard.js](../web/dashboard.js) | Entity/period selection, cards, charts, currency formatting, privacy display toggle and paginated detail. |
| [web/styles.css](../web/styles.css) | Responsive dashboard layout. |
| [tests/test_finance_kpi.py](../tests/test_finance_kpi.py) | Data/SQL integrity and HTTP regression tests. |
| [tests/test_qbo_sync.py](../tests/test_qbo_sync.py) | Report mapping, transport, safety and end-to-end fixture checks. |
| [docs/QBO_SYNC.md](../docs/QBO_SYNC.md) | Customer-authorized setup, report configuration and limits. |

## Design decisions

| Decision | Reason |
| --- | --- |
| Canonical monthly snapshot | Exports and report reads feed a single definition layer; source methods cannot double-count the same entity/month. |
| Atomic indexed SQL warehouse | Stream detail in batches, aggregate in SQL and reconcile to separate report totals; commit a verified scope only when all checks pass. |
| Separate monthly flows and ending positions | Do not sum monthly cash, receivables, or payables across periods; compare compatible accrual/currency scopes and show missing results as gaps. |
| Source-aware drilldown | Mapped export lines can support detailed investigation; API report snapshots expose only report-level provenance. |
| Private-by-design local prototype | Loopback read-only UI, display hiding, no public financial samples. Display hiding is not access control; a real deployment needs authentication and security review. |

## How to validate

Follow the [reproducible quick start](../README.md) with generated fictional data, then run:

```bash
python -m unittest discover -s tests -v
```

Verified behavior includes:

- P&L and balance-sheet identities, missing/duplicate/mislabeled scopes, negative values and source-line validation.
- Batched export ingestion, report control ties and explicit replacement instead of silent source conflicts.
- Provider fixture report headers, accounting currency and dates, optional absent-group logic, retry and no remote writes.
- Independent local benchmark: 1,000,208 fictional detail records, 26 monthly entity scopes, 100 indexed dashboard queries; measured 17.478 seconds ingestion and 0.686 ms median model query on the test machine. These are local synthetic results, not a production SLA.

Use the repository's test workflow to reproduce results; the first private GitHub workflow completed successfully; consult the Actions tab for current status. No fixed financial samples, company data, secrets, private output or certifications are included.

## Next milestones

- Verify real customer-owned QuickBooks OAuth credentials and authorized sandbox report schema, including fiscal period headers and reporting selectors.
- For multi-user or heavier deployments, benchmark a partitioned warehouse (such as DuckDB/Parquet, PostgreSQL or cloud SQL), idempotent staging with durable version controls, role-based access, and monitoring before migration. These are design extensions, not current integrations.
- Add separately sourced SaaS subscription metrics, invoice aging, cash-flow and budget variance only with the necessary source data and independent reconciliations.

Feedback on correctness, data contracts and clearer documentation is welcome. Do not share confidential data in public issues or pull requests.
