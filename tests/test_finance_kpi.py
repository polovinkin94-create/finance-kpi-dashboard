import csv
import http.client
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from finance_kpi import (DataError,METRICS,SNAPSHOT_HEADERS,DETAIL_HEADERS,ingest,cents,money,
                          dashboard_data,drilldown,scope_list,readonly,explain)
from generate_demo import generate
from dashboard_server import make_handler


class ModelTests(unittest.TestCase):
    def setUp(self):
        a=tempfile.TemporaryDirectory();self.addCleanup(a.cleanup)
        self.folder=pathlib.Path(a.name); self.input=self.folder/"input"
        generate(self.input,rows=620,seed="test-data",months=13,entities=2)
        self.db=self.folder/"model.db"; self.control=self.input/"control.csv"
        self.detail=self.input/"detail.csv"; self.mapping=self.input/"mappings.csv"

    def copy_rows(self,path,fn,name):
        with path.open(newline="") as f:
            reader=csv.DictReader(f); headers=reader.fieldnames; rows=list(reader)
        fn(rows)
        dest=self.folder/name
        with dest.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=headers);w.writeheader();w.writerows(rows)
        return dest

    def export(self,replace=False,detail=None,control=None,mapping=None):
        return ingest(self.db,control or self.control,"export",replace,detail or self.detail,mapping or self.mapping)

    def first_snapshot(self):
        with self.control.open(newline="") as f:
            rows=list(csv.DictReader(f))
        key=(rows[0]["entity"],rows[0]["period"])
        return self.copy_rows(self.control,lambda rs:rs.__setitem__(slice(None),[r for r in rs if (r["entity"],r["period"])==key]),"single.csv")

    def metrics_rows(self):
        with self.control.open(newline="") as f:
            return list(csv.DictReader(f))

    def test_export_sql_tie_out_and_drilldown(self):
        r=self.export()
        self.assertEqual(r["loaded"],26)
        self.assertGreaterEqual(r["input_detail_records"],620)
        scopes=scope_list(self.db)
        scope=scopes[0]
        view=dashboard_data(self.db,scope["entity"],scope["period"])
        self.assertEqual(set(view["current"]["metrics"]),set(METRICS))
        self.assertEqual(view["scope"]["source_kind"],"export")
        self.assertTrue(view["scope"]["detail_available"])
        p=drilldown(self.db,scope["entity"],scope["period"],"net_income",limit=100)
        self.assertTrue(p["detail_available"])
        values=sum(cents(x["contribution"]) for x in p["rows"])
        self.assertEqual(values,cents(p["value"]))
        self.assertTrue(any("PRIMARY KEY" in s or "INDEX" in s for s in explain(self.db)))

    def test_exact_replay_retains_load_provenance_and_detail(self):
        first=self.export()
        before=scope_list(self.db)
        again=self.export()
        self.assertEqual(first["loaded"],26)
        self.assertEqual(again["replayed"],26)
        self.assertEqual(again["replaced"],0)
        self.assertEqual(scope_list(self.db),before)

    def test_sync_replacement_clears_export_detail(self):
        self.export()
        single=self.first_snapshot()
        with single.open(newline="") as f:
            row=next(csv.DictReader(f))
        with self.assertRaisesRegex(DataError,"scope conflict"):
            ingest(self.db,single,"sync")
        r=ingest(self.db,single,"sync",replace=True)
        self.assertEqual(r["replaced"],1)
        view=dashboard_data(self.db,row["entity"],row["period"])
        self.assertEqual(view["scope"]["source_kind"],"sync")
        self.assertFalse(view["scope"]["detail_available"])
        self.assertFalse(drilldown(self.db,row["entity"],row["period"],"cash")["detail_available"])
        with closing(readonly(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM export_detail WHERE entity=? AND period=?",(row["entity"],row["period"])).fetchone()[0],0)
        self.assertEqual(len(scope_list(self.db)),26)

    def test_atomic_multi_scope_conflict_rejects_even_new_scope(self):
        single=self.first_snapshot();ingest(self.db,single,"sync")
        def alter(rows):
            for r in rows:
                r["source_ref"]="new:"+r["source_ref"]
        changed=self.copy_rows(self.control,alter,"changed.csv")
        with self.assertRaisesRegex(DataError,"scope conflict"):
            ingest(self.db,changed,"sync")
        self.assertEqual(len(scope_list(self.db)),1)

    def test_same_value_different_provenance_requires_explicit_replace(self):
        p=self.first_snapshot();ingest(self.db,p,"sync")
        q=self.copy_rows(p,lambda rows:rows[0].update(source_ref="new-read-reference"),"fresh.csv")
        with self.assertRaisesRegex(DataError,"scope conflict"):
            ingest(self.db,q,"sync")
        self.assertEqual(ingest(self.db,q,"sync",True)["replaced"],1)

    def test_snapshot_missing_metric_fails(self):
        p=self.copy_rows(self.control,lambda rows:rows.pop(0),"missing.csv")
        with self.assertRaisesRegex(DataError,"each required metric"):
            ingest(self.db,p,"export")
        self.assertEqual(scope_list(self.db),[])

    def test_snapshot_duplicate_metric_fails(self):
        p=self.copy_rows(self.control,lambda rows:rows.append(dict(rows[0])),"duplicate.csv")
        with self.assertRaisesRegex(DataError,"duplicate metric"):
            ingest(self.db,p,"sync")

    def test_snapshot_mixed_currency_fails(self):
        p=self.copy_rows(self.control,lambda rows:rows[0].update(currency="EUR" if rows[0]["currency"]=="USD" else "USD"),"mixed.csv")
        with self.assertRaisesRegex(DataError,"mixed currency"):
            ingest(self.db,p,"sync")

    def test_snapshot_income_identity_and_exact_cents(self):
        p=self.copy_rows(self.control,lambda rows:rows[0].update(value=money(cents(rows[0]["value"])+1)),"wrong.csv")
        with self.assertRaisesRegex(DataError,"income statement identity"):
            ingest(self.db,p,"sync")
        bad=self.copy_rows(self.control,lambda rows:rows[0].update(value=rows[0]["value"]+"1"),"precision.csv")
        with self.assertRaisesRegex(DataError,"decimal text"):
            ingest(self.db,bad,"sync")

    def test_snapshot_balance_sheet_identity(self):
        p=self.copy_rows(self.control,lambda rows:next(r for r in rows if r["metric"]=="total_assets").update(value="0"),"badbs.csv")
        with self.assertRaisesRegex(DataError,"balance sheet identity"):
            ingest(self.db,p,"sync")

    def test_negative_legitimate_natural_balance(self):
        single=self.first_snapshot()
        def change(rows):
            r={x["metric"]:x for x in rows}
            cash=cents(r["cash"]["value"])
            delta=-2*cash
            for metric in ("cash","current_assets","total_assets","total_equity"):
                r[metric]["value"]=money(cents(r[metric]["value"])+delta)
        p=self.copy_rows(single,change,"negative.csv")
        ingest(self.db,p,"sync")
        s=scope_list(self.db)[0]; view=dashboard_data(self.db,s["entity"],s["period"])
        self.assertLess(cents(view["current"]["metrics"]["cash"]),0)

    def test_export_changed_value_detected_independently(self):
        p=self.copy_rows(self.detail,lambda rows:rows[0].update(value=money(cents(rows[0]["value"])+1)),"tampered.csv")
        with self.assertRaises(DataError):
            self.export(detail=p)
        self.assertEqual(scope_list(self.db),[])

    def test_export_same_totals_changed_source_requires_replace(self):
        self.export()
        p=self.copy_rows(self.detail,lambda rows:rows[0].update(source_ref="different-evidence"),"new_detail.csv")
        with self.assertRaisesRegex(DataError,"scope conflict"):
            self.export(detail=p)
        result=self.export(detail=p,replace=True)
        self.assertEqual(result["replaced"],1)
        self.assertEqual(result["replayed"],25)

    def test_duplicate_detail_record_or_ending_account(self):
        p=self.copy_rows(self.detail,lambda rows:rows.append(dict(rows[0])),"dup_detail.csv")
        with self.assertRaisesRegex(DataError,"duplicate record"):
            self.export(detail=p)
        def duplicate_ending(rows):
            ending=next(r for r in rows if r["record_kind"]=="ENDING")
            rows.append(dict(ending,record_id="EXTRA-END"))
        p=self.copy_rows(self.detail,duplicate_ending,"dup_ending.csv")
        with self.assertRaisesRegex(DataError,"ending-balance account"):
            self.export(detail=p)

    def test_missing_mapping_and_wrong_natural_sign(self):
        p=self.copy_rows(self.mapping,lambda rows:rows.pop(0),"incomplete_mapping.csv")
        with self.assertRaisesRegex(DataError,"missing explicit"):
            self.export(mapping=p)
        p=self.copy_rows(self.mapping,lambda rows:rows[0].update(natural_sign="1" if rows[0]["natural_sign"]=="-1" else "-1"),"wrong_sign.csv")
        with self.assertRaisesRegex(DataError,"natural sign"):
            self.export(mapping=p)

    def test_missing_category_even_zero_fails(self):
        with self.mapping.open(newline="") as f:
            row=next(csv.DictReader(f))
        p=self.copy_rows(self.detail,lambda rows:rows.__setitem__(slice(None),[r for r in rows if r["account_code"]!=row["account_code"]]),"missing_category.csv")
        with self.assertRaisesRegex(DataError,"every flow/ending category"):
            self.export(detail=p)

    def test_cross_currency_comparison_gap_and_yoy(self):
        rows=self.metrics_rows()
        current=(rows[0]["entity"],"2026-01"); prior=(current[0],"2025-12")
        def change(rs):
            for r in rs:
                if (r["entity"],r["period"])==prior:
                    r["currency"]="EUR" if r["currency"]=="USD" else "USD"
        p=self.copy_rows(self.control,change,"changed_currency.csv")
        ingest(self.db,p,"sync")
        view=dashboard_data(self.db,*current)
        self.assertIsNone(view["comparisons"]["mom"]["period"])
        self.assertEqual(view["comparisons"]["yoy"]["period"],"2025-01")
        self.assertIsNone(next(r for r in view["trend"] if r["period"]=="2025-12")["metrics"])

    def test_undefined_margin_current_ratio_growth_not_fabricated(self):
        p=self.first_snapshot()
        def change(rows):
            d={r["metric"]:r for r in rows}
            revenue=cents(d["revenue"]["value"])
            d["revenue"]["value"]=money(0)
            d["net_income"]["value"]=money(cents(d["net_income"]["value"])-revenue)
            current=cents(d["current_liabilities"]["value"])
            d["current_liabilities"]["value"]=money(0)
            d["total_liabilities"]["value"]=money(cents(d["total_liabilities"]["value"])-current)
            d["total_equity"]["value"]=money(cents(d["total_equity"]["value"])+current)
        p=self.copy_rows(p,change,"zero_denoms.csv")
        ingest(self.db,p,"sync")
        s=scope_list(self.db)[0];v=dashboard_data(self.db,s["entity"],s["period"])
        self.assertIsNone(v["current"]["gross_margin"])
        self.assertIsNone(v["current"]["net_margin"])
        self.assertIsNone(v["current"]["current_ratio"])
        self.assertIsNone(v["comparisons"]["mom"]["revenue_growth"])

    def test_demo_balance_sheet_scale_and_identity(self):
        scopes={}
        for row in self.metrics_rows():
            key=(row["entity"],row["period"])
            scopes.setdefault(key,{})[row["metric"]]=cents(row["value"])
        for metrics in scopes.values():
            scale=max(abs(metrics[k]) for k in ("revenue","cogs","opex","other_income","other_expense"))
            self.assertGreaterEqual(metrics["cash"],scale*70//100)
            self.assertLessEqual(metrics["cash"],scale*130//100)
            self.assertGreater(metrics["ar"],0)
            self.assertGreater(metrics["ap"],0)
            self.assertGreater(metrics["total_equity"],0)
            self.assertEqual(metrics["total_assets"],metrics["total_liabilities"]+metrics["total_equity"])

    def test_ending_balances_not_summed_across_periods(self):
        self.export()
        for s in scope_list(self.db):
            v=dashboard_data(self.db,s["entity"],s["period"])
            source=next(r for r in self.metrics_rows() if (r["entity"],r["period"],r["metric"])==(s["entity"],s["period"],"cash"))
            self.assertEqual(cents(v["current"]["metrics"]["cash"]),cents(source["value"]))

    def test_http_api_and_assets_read_only(self):
        self.export()
        server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(self.db))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with closing(http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)) as conn:
                conn.request("GET","/");r=conn.getresponse();html=r.read().decode()
                self.assertEqual(r.status,200);self.assertIn("Select entity",html);self.assertIn("Hide amounts",html)
                conn.request("GET","/api/scopes");r=conn.getresponse();scopes=json.loads(r.read());self.assertEqual(r.status,200)
                s=scopes[0]
                conn.request("GET",f"/api/dashboard?entity={s['entity']}&period={s['period']}")
                r=conn.getresponse();data=json.loads(r.read());self.assertEqual(r.status,200);self.assertEqual(data["scope"]["entity"],s["entity"])
                conn.request("GET",f"/api/drilldown?entity={s['entity']}&period={s['period']}&metric=revenue")
                r=conn.getresponse();self.assertTrue(json.loads(r.read())["detail_available"]);self.assertEqual(r.status,200)
                conn.request("POST","/api/scopes");r=conn.getresponse();r.read();self.assertEqual(r.status,405)
                conn.request("GET","/api/scopes",headers={"Host":"bad.example"});r=conn.getresponse();r.read();self.assertEqual(r.status,403)
        finally:
            server.shutdown();server.server_close();thread.join(timeout=5)

    def test_cli_snapshot_and_export(self):
        args=[sys.executable,str(ROOT/"finance_kpi.py"),"load-export","--db",str(self.db),"--detail",str(self.detail),"--mapping",str(self.mapping),"--control",str(self.control)]
        run=subprocess.run(args,check=True,capture_output=True,text=True)
        self.assertIn('"loaded": 26',run.stdout)
        p=self.first_snapshot()
        args=[sys.executable,str(ROOT/"finance_kpi.py"),"load-snapshot","--db",str(self.db),"--snapshot",str(p),"--source","sync"]
        fail=subprocess.run(args,capture_output=True,text=True)
        self.assertEqual(fail.returncode,2)
        ok=subprocess.run(args+["--replace"],check=True,capture_output=True,text=True)
        self.assertIn('"replaced": 1',ok.stdout)


if __name__=="__main__":
    unittest.main()
