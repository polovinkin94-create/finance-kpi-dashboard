import csv
import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from qbo_mock_demo import EXAMPLE, MockServer, demo_env, PL, BS
from qbo_sync import (HEADERS, METRICS, SyncError, amount_value, read_config,
                      run_sync, validate_config, load_json_bytes)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / "snapshot.csv"
        self.config = read_config(EXAMPLE)

    def sync(self, mock, **kw):
        return run_sync(self.config, kw.pop("start", "2026-02"), kw.pop("end", "2026-02"),
                        self.output, confirm_read=kw.pop("confirm_read", True),
                        environ=kw.pop("environ", demo_env()), transport=mock.transport(kw.pop("sleep", lambda _: None)),
                        **kw)

    def mutate(self, callback):
        def mutation(report, period, payload, count):
            callback(report, payload)
            return 200, {}, payload
        return MockServer(mutate=mutation)

    def reject(self, mutation):
        with self.mutate(mutation) as mock:
            with self.assertRaises(SyncError):
                self.sync(mock)
            self.assertFalse(self.output.exists())

    def test_wire_contract_and_canonical_snapshot(self):
        with MockServer() as mock:
            result = self.sync(mock, end="2026-03")
            self.assertEqual(result["snapshot_row_count"], len(METRICS)*2)
            self.assertEqual(result["remote_write_operations"], 0)
            self.assertEqual(len(mock.events), 4)
            for method, path, query, bearer in mock.events:
                self.assertEqual(method, "GET")
                self.assertTrue(bearer)
                self.assertRegex(path, r"^/v3/company/[0-9]+/reports/(ProfitAndLoss|BalanceSheet)$")
                self.assertEqual(query["minorversion"], ["75"])
                self.assertEqual(query["accounting_method"], ["Accrual"])
                self.assertEqual(query["summarize_column_by"], ["Total"])
            self.assertEqual(mock.events[0][2]["end_date"], ["2026-02-28"])
        with self.output.open() as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames, list(HEADERS))
            rows = list(reader)
        for period in ("2026-02", "2026-03"):
            month = [r for r in rows if r["period"] == period]
            self.assertEqual(set(r["metric"] for r in month), set(METRICS))
            self.assertEqual(len(month), len(METRICS))
            values = {r["metric"]: Decimal(r["value"]) for r in month}
            self.assertLess(values["other_income"], 0)
            self.assertEqual(values["revenue"]-values["cogs"]-values["opex"]+values["other_income"]-values["other_expense"], values["net_income"])
            self.assertEqual(values["total_assets"], values["total_liabilities"]+values["total_equity"])
            for row in month:
                self.assertEqual((row["entity"], row["currency"], row["basis"]), ("example", "USD", "ACCRUAL"))
                ref = row["source_ref"]
                self.assertTrue(ref.isprintable() and len(ref) <= 300)
                self.assertNotIn("synthetic-loopback-only", ref)
                self.assertNotIn("/company/", ref)

    def test_confirmation_and_credentials_precede_network(self):
        with MockServer() as mock:
            for args in ({"confirm_read":False}, {"environ":{}}, {"environ":{**demo_env(), "QBO_REALM_ID_EXAMPLE":"bad"}}):
                with self.assertRaises(SyncError): self.sync(mock, **args)
            self.assertEqual(mock.events, [])

    def test_exact_replay_and_explicit_replace(self):
        with MockServer() as mock:
            self.sync(mock)
            old = self.output.read_bytes()
            self.assertEqual(self.sync(mock)["output_state"], "unchanged")
        with self.mutate(lambda r,p: p["Header"].update(Time="2026-12-28T18:00:00-08:00")) as mock:
            with self.assertRaises(SyncError): self.sync(mock)
            self.assertEqual(self.output.read_bytes(), old)
            self.assertEqual(self.sync(mock, replace=True)["output_state"], "written")
            self.assertNotEqual(old, self.output.read_bytes())

    def test_header_basis_currency_scope_and_period_gate(self):
        for key, value in (("ReportBasis","Cash"),("Currency","JPY"),("StartPeriod","2026-01-01"),
                           ("EndPeriod","2026-03-01"),("Class","Filtered"),("SummarizeColumnsBy","Months")):
            with self.subTest(key=key):
                self.reject(lambda r,p: p["Header"].update({key:value}) if r==BS else None)

    def test_header_empty_and_scaled_reports_rejected(self):
        self.reject(lambda r,p: p["Header"]["Option"][1].update(Value="true"))
        self.reject(lambda r,p: p["Columns"]["Column"][1].update(ColTitle="Thousands"))
        self.reject(lambda r,p: p["Columns"]["Column"].append({"ColTitle":"Total","ColType":"Money"}))

    def test_duplicate_section_and_required_total_gate(self):
        self.reject(lambda r,p: p["Rows"]["Row"].append(p["Rows"]["Row"][0]))
        self.reject(lambda r,p: p["Rows"]["Row"][0].pop("Summary"))

    def test_optional_zero_requires_absent_whole_group(self):
        control = self.config["profiles"]["fictional-us-report"]["reports"][PL]["metrics"]["other_income"]
        control.update(when_absent="zero_if_section_absent", absence_reason="Synthetic approved no-activity section")
        def change(report,p):
            if report != PL: return
            rows=p["Rows"]["Row"]
            absent=next(x for x in rows if x["group"]=="OtherIncome")
            net=next(x for x in rows if x["group"]=="NetIncome")
            cell=net["Summary"]["ColData"][1]
            cell["value"]=format(Decimal(cell["value"])-Decimal(absent["Summary"]["ColData"][1]["value"]),".2f")
            rows.remove(absent)
        with self.mutate(change) as mock:
            self.sync(mock)
        with self.output.open() as handle:
            row=next(r for r in csv.DictReader(handle) if r["metric"]=="other_income")
        self.assertEqual(Decimal(row["value"]), Decimal(0))
        self.assertIn("approved-absent-group-zero", row["source_ref"])
        self.output.unlink()
        self.reject(lambda r,p: next(x for x in p["Rows"]["Row"] if x["group"]=="OtherIncome").pop("Summary") if r==PL else None)

    def test_reconciliation_failures(self):
        for report in (PL, BS):
            def mismatch(r,p):
                if r==report:
                    cell=p["Rows"]["Row"][0]["Summary"]["ColData"][1]
                    cell["value"]=str(Decimal(cell["value"])+Decimal(1))
            self.reject(mismatch)

    def test_malformed_and_truncated(self):
        self.reject(lambda r,p: p["Rows"]["Row"][0]["Summary"]["ColData"][0].update(value="Unable to display more data"))
        self.reject(lambda r,p: p["Rows"]["Row"][0]["Summary"]["ColData"][1].update(value="not money"))
        with MockServer(mutate=lambda *args:(200,{},{"Fault":{}})) as mock:
            with self.assertRaises(SyncError): self.sync(mock)

    def test_throttle_and_transient_retry(self):
        delays=[]
        def transient(r,period,p,count):
            return (429,{"Retry-After":"70"}, {}) if count==1 else ((503,{}, {}) if count==2 else (200,{},p))
        with MockServer(mutate=transient) as mock:
            self.sync(mock,sleep=delays.append)
            self.assertEqual(len(mock.events),4)
        self.assertIn(70,delays)
        self.assertTrue(self.output.exists())

    def test_auth_and_redirect_are_not_retried(self):
        for status in (401,403,302):
            with MockServer(mutate=lambda *args:(status,{"Location":"http://127.0.0.1:1/other"},{})) as mock:
                with self.assertRaises(SyncError): self.sync(mock)
                self.assertEqual(len(mock.events),1)
                self.assertFalse(self.output.exists())

    def test_failed_later_report_never_replaces_prior_snapshot(self):
        with MockServer() as mock: self.sync(mock)
        old=self.output.read_bytes()
        def later(r,period,p,count): return (401,{}, {}) if count>2 else (200,{},p)
        with MockServer(mutate=later) as mock:
            with self.assertRaises(SyncError): self.sync(mock,end="2026-03",replace=True)
        self.assertEqual(self.output.read_bytes(),old)

    def test_json_and_currency_constraints(self):
        with self.assertRaises(SyncError): load_json_bytes(b'{"x":{"y":1,"y":2}}')
        self.config["entities"][0]["currency"]="JPY"
        with self.assertRaises(SyncError): validate_config(self.config)
        for val in ("1E4", "1.001", "1,000", "999999999999999999999"):
            with self.assertRaises(SyncError): amount_value(val)


if __name__ == "__main__":
    unittest.main()
