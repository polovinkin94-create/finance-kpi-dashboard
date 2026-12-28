"""Run a synthetic QuickBooks Reports wire demo locally, without credentials or network access beyond loopback."""
from __future__ import annotations

import argparse
import json
import random
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse, parse_qs

if __package__:
    from .qbo_sync import QBOReports, read_config, run_sync, month_window
else:
    from qbo_sync import QBOReports, read_config, run_sync, month_window
PL, BS = "ProfitAndLoss", "BalanceSheet"

EXAMPLE = Path(__file__).parent / "config" / "qbo_sync.example.json"


def build_report(report, period, currency="USD", seed="demo"):
    rng = random.Random(f"{seed}:{period}")
    def n(): return rng.randrange(10**3, 10**7)
    def money(cents):
        whole, fraction = divmod(abs(cents), 100)
        return f"{'-' if cents < 0 else ''}{whole}.{fraction:02}"
    def cells(label, value): return [{"value": label}, {"value": value}]
    def section(group, label, total, children=()):
        return {"type": "Section", "group": group,
                "Header": {"ColData": cells(label, "")},
                "Rows": {"Row": list(children)},
                "Summary": {"ColData": cells(label, money(total))}}
    def data(label, total): return {"type": "Data", "ColData": cells(label, money(total))}
    revenue, cogs, opex, other_income, other_expense = n(), n(), n(), -n(), n()
    cash, ar, ap, other_ca, fixed, other_cl, long_term = [n() for _ in range(7)]
    cur_assets = cash + ar + other_ca
    assets = cur_assets + fixed
    cur_liab = ap + other_cl
    liabilities = cur_liab + long_term
    equity = assets - liabilities
    if report == PL:
        rows = [
            section("Income", "Total Income", revenue, [data("Synthetic sales", revenue)]),
            section("COGS", "Total Cost of Goods Sold", cogs),
            section("Expenses", "Total Expenses", opex),
            section("OtherIncome", "Total Other Income", other_income),
            section("OtherExpenses", "Total Other Expenses", other_expense),
            section("NetIncome", "Net Income", revenue - cogs - opex + other_income - other_expense),
        ]
    else:
        rows = [
            section("Assets", "Total Assets", assets, [
                section("CurrentAssets", "Total Current Assets", cur_assets, [
                    section("BankAccounts", "Total Bank Accounts", cash),
                    section("AR", "Total Accounts Receivable", ar),
                    section("OtherCurrentAssets", "Total Other Current Assets", other_ca)]),
                section("FixedAssets", "Total Fixed Assets", fixed)]),
            section("LiabilitiesAndEquity", "Total Liabilities and Equity", assets, [
                section("Liabilities", "Total Liabilities", liabilities, [
                    section("CurrentLiabilities", "Total Current Liabilities", cur_liab, [
                        section("AP", "Total Accounts Payable", ap),
                        section("OtherCurrentLiabilities", "Total Other Current Liabilities", other_cl)]),
                    section("LongTermLiabilities", "Total Long-Term Liabilities", long_term)]),
                section("Equity", "Total Equity", equity)])
        ]
    start, end = month_window(period)
    return {
        "Header": {"Time": "2026-12-27T18:00:00-08:00", "ReportName": report,
                   "ReportBasis": "Accrual", "StartPeriod": start, "EndPeriod": end,
                   "SummarizeColumnsBy": "Total", "Currency": currency,
                   "Option": [{"Name": "AccountingStandard", "Value": "account"},
                              {"Name": "NoReportData", "Value": "false"}]},
        "Columns": {"Column": [
            {"ColTitle": "", "ColType": "Account", "MetaData": [{"Name": "ColKey", "Value": "account"}]},
            {"ColTitle": "Total", "ColType": "Money", "MetaData": [{"Name": "ColKey", "Value": "total"}]}]},
        "Rows": {"Row": rows},
    }


class MockServer:
    """Fixture server, using actual loopback HTTP and injectable response failures."""
    def __init__(self, seed="demo", mutate=None):
        self.events = []
        self.seed = seed
        self.mutate = mutate

    def __enter__(self):
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                uri = urlparse(self.path)
                q = parse_qs(uri.query)
                segments = uri.path.strip("/").split("/")
                report = segments[-1]
                period = q.get("start_date", [""])[0][:7]
                owner.events.append((self.command, uri.path, q, self.headers.get("Authorization", "").startswith("Bearer ")))
                if len(segments) != 5 or report not in (PL, BS):
                    self.send_error(404)
                    return
                payload = build_report(report, period, seed=owner.seed)
                status, headers = 200, {}
                if owner.mutate:
                    status, headers, payload = owner.mutate(report, period, payload, len(owner.events))
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for key, value in headers.items(): self.send_header(key, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def transport(self, sleep=lambda _: None):
        return QBOReports("sandbox", 75, _base_url=self.base, _sleep=sleep)


def demo_env():
    return {"QBO_REALM_ID_EXAMPLE": "12345", "QBO_ACCESS_TOKEN_EXAMPLE": "synthetic-loopback-only"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2026-01")
    parser.add_argument("--end", default="2026-03")
    parser.add_argument("--seed", default="portfolio-review")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replace-output", action="store_true")
    args = parser.parse_args()
    with MockServer(args.seed) as mock:
        results = run_sync(read_config(EXAMPLE), args.start, args.end, args.output,
                           confirm_read=True, replace=args.replace_output,
                           environ=demo_env(), transport=mock.transport())
    results["provider"] = "synthetic-loopback"
    results["http_get_count"] = len(mock.events)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
