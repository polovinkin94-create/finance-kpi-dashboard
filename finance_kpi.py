"""Local finance KPI warehouse: validated snapshots, normalized exports and read-only queries."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

SNAPSHOT_HEADERS = ["entity", "period", "currency", "basis", "metric", "value", "source_ref"]
DETAIL_HEADERS = ["entity", "period", "currency", "basis", "record_id", "record_kind", "account_code", "value", "source_ref"]
MAPPING_HEADERS = ["account_code", "record_kind", "category", "natural_sign"]
METRICS = ("revenue","cogs","opex","other_income","other_expense","net_income","cash","ar","ap",
           "current_assets","current_liabilities","total_assets","total_liabilities","total_equity")
FLOW = {"REVENUE","COGS","OPEX","OTHER_INCOME","OTHER_EXPENSE"}
ENDING = {"CASH","AR","OTHER_CURRENT_ASSETS","NONCURRENT_ASSETS","AP","OTHER_CURRENT_LIABILITIES","NONCURRENT_LIABILITIES","EQUITY"}
SIGNS = {c: -1 if c in {"REVENUE","OTHER_INCOME","AP","OTHER_CURRENT_LIABILITIES","NONCURRENT_LIABILITIES","EQUITY"} else 1 for c in FLOW|ENDING}
METRIC_CATEGORIES = {
    "revenue": ("REVENUE",), "cogs": ("COGS",), "opex": ("OPEX",),
    "other_income": ("OTHER_INCOME",), "other_expense": ("OTHER_EXPENSE",),
    "net_income": tuple(sorted(FLOW)), "cash": ("CASH",), "ar": ("AR",), "ap": ("AP",),
    "current_assets": ("CASH","AR","OTHER_CURRENT_ASSETS"),
    "current_liabilities": ("AP","OTHER_CURRENT_LIABILITIES"),
    "total_assets": ("CASH","AR","OTHER_CURRENT_ASSETS","NONCURRENT_ASSETS"),
    "total_liabilities": ("AP","OTHER_CURRENT_LIABILITIES","NONCURRENT_LIABILITIES"),
    "total_equity": ("EQUITY",),
}
# ISO 4217 currencies supported by the deliberately fixed two-decimal warehouse.
CURRENCIES = {"USD","CAD","EUR","GBP","AUD","NZD","CHF","SGD","HKD","CNY","INR","MXN","BRL","ZAR",
              "PLN","NOK","SEK","DKK","AED","SAR","ILS","TRY","CZK","HUF","RON","THB","MYR","PHP","IDR"}
ENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
PERIOD = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])\Z")
MONEY = re.compile(r"-?[0-9]{1,14}(\.[0-9]{1,2})?\Z")
# Bounds protect SQLite exact integer SUM and JavaScript safe-integer chart inputs.
MAX_CENTS = 9_000_000_000_000_000
BATCH = 5000
SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS scopes(
    entity TEXT NOT NULL, period TEXT NOT NULL, currency TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(basis='ACCRUAL'), source_kind TEXT NOT NULL CHECK(source_kind IN ('export','sync')),
    digest TEXT NOT NULL, loaded_at TEXT NOT NULL, detail_available INTEGER NOT NULL,
    PRIMARY KEY(entity,period)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS scopes_currency_entity_period ON scopes(currency,entity,period);
CREATE TABLE IF NOT EXISTS monthly_metric(
    entity TEXT NOT NULL, period TEXT NOT NULL, metric TEXT NOT NULL, value_cents INTEGER NOT NULL,
    source_ref TEXT NOT NULL, PRIMARY KEY(entity,period,metric),
    FOREIGN KEY(entity,period) REFERENCES scopes(entity,period) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS export_detail(
    entity TEXT NOT NULL,period TEXT NOT NULL,record_id TEXT NOT NULL,record_kind TEXT NOT NULL,
    account_code TEXT NOT NULL,category TEXT NOT NULL,natural_cents INTEGER NOT NULL,source_ref TEXT NOT NULL,
    PRIMARY KEY(entity,period,record_id),
    FOREIGN KEY(entity,period) REFERENCES scopes(entity,period) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS detail_scope_category ON export_detail(entity,period,category,record_id);
"""


class DataError(ValueError):
    """Input or scope integrity failure."""


def cents(value: str) -> int:
    if not MONEY.fullmatch(value):
        raise DataError("monetary value must be decimal text with at most two fractional digits")
    result = int(Decimal(value) * 100)
    bounded(result)
    return result


def bounded(value: int) -> int:
    if abs(value)>MAX_CENTS:
        raise DataError("monetary value exceeds exact warehouse range")
    return value


def money(value: int) -> str:
    return f"{Decimal(value).scaleb(-2):.2f}"


def scope(row: dict) -> tuple[str,str,str,str]:
    e,p,c,b = (row[k] for k in ("entity","period","currency","basis"))
    if not ENTITY.fullmatch(e):
        raise DataError("invalid local entity alias")
    if not PERIOD.fullmatch(p) or p[:4]=="0000":
        raise DataError("period must be YYYY-MM")
    if c not in CURRENCIES:
        raise DataError("unsupported two-decimal ISO currency")
    if b!="ACCRUAL":
        raise DataError("only ACCRUAL basis is supported")
    return e,p,c,b


def reference(value: str) -> str:
    if not value or value!=value.strip() or len(value)>300 or not value.isprintable():
        raise DataError("source_ref must be nonempty, printable and at most 300 characters")
    return value


def identifier(value: str) -> str:
    if not IDENTIFIER.fullmatch(value):
        raise DataError("invalid account code or record identifier")
    return value


def read_rows(path: Path, headers: list[str]):
    try:
        with Path(path).open(encoding="utf-8-sig",newline="") as f:
            reader=csv.DictReader(f,strict=True)
            if reader.fieldnames!=headers:
                raise DataError(f"{path.name}: exact header required: {','.join(headers)}")
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    raise DataError(f"{path.name}:{reader.line_num}: bad row shape")
                yield row
    except (OSError,UnicodeError,csv.Error) as exc:
        raise DataError(f"{path.name}: invalid CSV: {exc}") from exc


def file_sha(path: Path) -> str:
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()


def check_metrics(v: dict) -> None:
    if set(v)!=set(METRICS):
        raise DataError("scope must contain each required metric exactly once")
    if v["revenue"]-v["cogs"]-v["opex"]+v["other_income"]-v["other_expense"]!=v["net_income"]:
        raise DataError("income statement identity failed")
    if v["total_assets"]!=v["total_liabilities"]+v["total_equity"]:
        raise DataError("balance sheet identity failed")


def warehouse(path: Path):
    conn=sqlite3.connect(path, timeout=30)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA temp_store=FILE")
    conn.executescript(SCHEMA)
    return conn


def readonly(path: Path):
    if not path.is_file():
        raise DataError("warehouse does not exist; ingest a snapshot first")
    conn=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=30)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def load_controls(conn, path):
    conn.execute("""CREATE TEMP TABLE stage_metric(entity TEXT,period TEXT,currency TEXT,basis TEXT,
                metric TEXT,value_cents INTEGER,source_ref TEXT,PRIMARY KEY(entity,period,metric)) WITHOUT ROWID""")
    original=file_sha(path)
    batch=[]
    try:
        for r in read_rows(path,SNAPSHOT_HEADERS):
            e,p,c,b=scope(r)
            if r["metric"] not in METRICS:
                raise DataError(f"unknown metric {r['metric']}")
            batch.append((e,p,c,b,r["metric"],cents(r["value"]),reference(r["source_ref"])))
            if len(batch)>=BATCH:
                conn.executemany("INSERT INTO stage_metric VALUES(?,?,?,?,?,?,?)",batch)
                batch.clear()
        conn.executemany("INSERT INTO stage_metric VALUES(?,?,?,?,?,?,?)",batch)
    except sqlite3.IntegrityError as exc:
        raise DataError("duplicate metric in canonical scope") from exc
    if file_sha(path)!=original:
        raise DataError("snapshot changed during ingestion; retry from stable file")
    groups={}
    for r in conn.execute("SELECT * FROM stage_metric ORDER BY entity,period,metric"):
        key=(r["entity"],r["period"])
        group=groups.setdefault(key,{"currency":r["currency"],"basis":r["basis"],"values":{},"refs":{}})
        if (group["currency"],group["basis"])!=(r["currency"],r["basis"]):
            raise DataError(f"mixed currency/basis in scope {key}")
        group["values"][r["metric"]]=r["value_cents"]
        group["refs"][r["metric"]]=r["source_ref"]
    if not groups:
        raise DataError("snapshot contains no scopes")
    for key,g in groups.items():
        try:
            check_metrics(g["values"])
        except DataError as exc:
            raise DataError(f"{key[0]} {key[1]}: {exc}") from exc
    return groups


def load_mappings(path):
    original=file_sha(path)
    result={}
    for r in read_rows(path,MAPPING_HEADERS):
        code=identifier(r["account_code"]);kind=r["record_kind"];category=r["category"]
        if (kind=="FLOW" and category not in FLOW) or (kind=="ENDING" and category not in ENDING) or kind not in {"FLOW","ENDING"}:
            raise DataError("mapping category incompatible with record kind")
        if r["natural_sign"]!=str(SIGNS[category]):
            raise DataError("mapping natural sign inconsistent with statement category")
        key=(code,kind)
        if key in result:
            raise DataError("duplicate account/kind mapping")
        result[key]=(category,SIGNS[category])
    if not result or file_sha(path)!=original:
        raise DataError("empty or unstable mapping input")
    return result


def metrics_from_categories(v):
    if set(v)!=FLOW|ENDING:
        raise DataError("detail scope must contain every flow/ending category; include explicit zero row if needed")
    result={m:sum(v[c] for c in cats) for m,cats in METRIC_CATEGORIES.items() if m!="net_income"}
    result["net_income"]=v["REVENUE"]-v["COGS"]-v["OPEX"]+v["OTHER_INCOME"]-v["OTHER_EXPENSE"]
    for val in result.values():
        bounded(val)
    check_metrics(result)
    return result


def stage_export(conn, detail_path, mapping_path, controls):
    mapping=load_mappings(mapping_path)
    conn.execute("""CREATE TEMP TABLE stage_detail(entity TEXT,period TEXT,currency TEXT,basis TEXT,record_id TEXT,
                record_kind TEXT,account_code TEXT,category TEXT,natural_cents INTEGER,source_ref TEXT,
                PRIMARY KEY(entity,period,record_id)) WITHOUT ROWID""")
    conn.execute("CREATE UNIQUE INDEX stage_ending_unique ON stage_detail(entity,period,account_code) WHERE record_kind='ENDING'")
    before=file_sha(detail_path)
    batch=[]; count=0
    try:
        for r in read_rows(detail_path,DETAIL_HEADERS):
            e,p,c,b=scope(r); key=(e,p)
            if key not in controls or (controls[key]["currency"],controls[key]["basis"])!=(c,b):
                raise DataError("detail scope differs from independent report control")
            lookup=(identifier(r["account_code"]),r["record_kind"])
            if lookup not in mapping:
                raise DataError("missing explicit account/kind mapping")
            category,sign=mapping[lookup]
            batch.append((e,p,c,b,identifier(r["record_id"]),r["record_kind"],lookup[0],
                          category,cents(r["value"])*sign,reference(r["source_ref"])))
            count+=1
            if len(batch)>=BATCH:
                conn.executemany("INSERT INTO stage_detail VALUES(?,?,?,?,?,?,?,?,?,?)",batch)
                batch.clear()
        conn.executemany("INSERT INTO stage_detail VALUES(?,?,?,?,?,?,?,?,?,?)",batch)
    except sqlite3.IntegrityError as exc:
        raise DataError("duplicate record ID or ending-balance account in scope") from exc
    if file_sha(detail_path)!=before:
        raise DataError("detail export changed during ingestion")
    # Cohort/month/category materialization via SQL, before matching independent snapshot.
    conn.execute("CREATE INDEX stage_detail_scope_category ON stage_detail(entity,period,category)")
    categories=defaultdict(dict)
    for r in conn.execute("SELECT entity,period,category,SUM(natural_cents) AS total FROM stage_detail GROUP BY entity,period,category"):
        categories[(r["entity"],r["period"])][r["category"]]=bounded(r["total"])
    if categories.keys()!=controls.keys():
        raise DataError("detail population does not match report scopes")
    for key,values in categories.items():
        reconstructed=metrics_from_categories(values)
        diffs=[m for m in METRICS if reconstructed[m]!=controls[key]["values"][m]]
        if diffs:
            raise DataError(f"{key[0]} {key[1]}: independent report tie-out failed for {','.join(diffs)}")
    return count


def digest_scope(conn, key, group, source, detail):
    info={"entity":key[0],"period":key[1],"currency":group["currency"],"basis":group["basis"],
          "source_kind":source,"detail":detail,"values":group["values"],"refs":group["refs"]}
    h=hashlib.sha256(json.dumps(info,sort_keys=True,separators=(",",":")).encode())
    if detail:
        # Canonical row order; changed lineage is not silently considered a replay.
        for r in conn.execute("""SELECT record_id,record_kind,account_code,category,natural_cents,source_ref
                                  FROM stage_detail WHERE entity=? AND period=? ORDER BY record_id""",key):
            h.update(json.dumps(tuple(r),separators=(",",":")).encode()+b"\n")
    return h.hexdigest()


def ingest(db, snapshot, source, replace=False, detail=None, mapping=None):
    if source not in {"export","sync"} or ((detail is not None)!=(mapping is not None)) or (detail and source!="export"):
        raise DataError("invalid source/detail option combination")
    conn=warehouse(Path(db))
    try:
        conn.execute("BEGIN IMMEDIATE")
        controls=load_controls(conn,Path(snapshot))
        records=stage_export(conn,Path(detail),Path(mapping),controls) if detail is not None else 0
        changes=[]
        result={"loaded":0,"replaced":0,"replayed":0,"input_detail_records":records}
        for key,g in sorted(controls.items()):
            digest=digest_scope(conn,key,g,source,detail is not None)
            existing=conn.execute("SELECT digest FROM scopes WHERE entity=? AND period=?",key).fetchone()
            if existing and existing["digest"]==digest:
                result["replayed"]+=1
                continue
            if existing and not replace:
                raise DataError(f"scope conflict {key[0]} {key[1]}; inspect and use explicit --replace")
            status="replaced" if existing else "loaded"
            changes.append((key,g,digest,status))
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        for (e,p),g,digest,status in changes:
            if status=="replaced":
                conn.execute("DELETE FROM scopes WHERE entity=? AND period=?",(e,p))
            conn.execute("INSERT INTO scopes VALUES(?,?,?,?,?,?,?,?)",
                         (e,p,g["currency"],g["basis"],source,digest,stamp,int(detail is not None)))
            conn.execute("""INSERT INTO monthly_metric SELECT entity,period,metric,value_cents,source_ref
                       FROM stage_metric WHERE entity=? AND period=?""",(e,p))
            if detail is not None:
                conn.execute("""INSERT INTO export_detail SELECT entity,period,record_id,record_kind,account_code,
                     category,natural_cents,source_ref FROM stage_detail WHERE entity=? AND period=?""",(e,p))
            result[status]+=1
        conn.commit()
        return result
    except sqlite3.Error as exc:
        conn.rollback()
        raise DataError(f"warehouse exact-integer or SQL control failed: {exc}") from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def previous_period(period, months):
    y,m=map(int,period.split("-"))
    n=y*12+m-1-months
    if n<12:
        return None
    return f"{n//12:04d}-{n%12+1:02d}"


def scope_list(db):
    with closing(readonly(Path(db))) as conn:
        return [dict(r) for r in conn.execute("""SELECT entity,period,currency,basis,source_kind,loaded_at,
                       detail_available FROM scopes ORDER BY entity,period DESC""")]


def _metric_view(conn, entity, period):
    values={r["metric"]:r["value_cents"] for r in conn.execute(
        "SELECT metric,value_cents FROM monthly_metric WHERE entity=? AND period=?",(entity,period))}
    if values:
        check_metrics(values)
    return values


def _ratio(num,den):
    return str((Decimal(num)/Decimal(den)).quantize(Decimal("0.0001"))) if den>0 else None


def _growth(current,prior):
    return _ratio(current-prior,prior) if prior is not None and prior>0 else None


def _point(period, v):
    return {"period":period,"metrics":{m:money(v[m]) for m in METRICS},
            "gross_profit":money(v["revenue"]-v["cogs"]),
            "gross_margin":_ratio(v["revenue"]-v["cogs"],v["revenue"]),
            "net_margin":_ratio(v["net_income"],v["revenue"]),
            "current_ratio":_ratio(v["current_assets"],v["current_liabilities"])}


def dashboard_data(db,entity,period):
    if not ENTITY.fullmatch(entity) or not PERIOD.fullmatch(period):
        raise DataError("invalid entity or period")
    with closing(readonly(Path(db))) as conn:
        # One consistent read snapshot; historical cash/AR/AP are ending balances, never summed.
        conn.execute("BEGIN")
        s=conn.execute("SELECT * FROM scopes WHERE entity=? AND period=?",(entity,period)).fetchone()
        if not s:
            raise DataError("no complete scope for selected entity/period")
        v=_metric_view(conn,entity,period)
        rows=conn.execute("""SELECT m.period,m.metric,m.value_cents FROM scopes s JOIN monthly_metric m USING(entity,period)
                   WHERE s.entity=? AND s.currency=? AND s.period BETWEEN ? AND ?
                   ORDER BY m.period,m.metric""",(entity,s["currency"],previous_period(period,11) or "0001-01",period))
        trend=defaultdict(dict)
        for r in rows:
            trend[r["period"]][r["metric"]]=r["value_cents"]
        points=[]
        # Preserve missing months as gaps rather than fabricate zeros or connect incompatible currencies.
        for months in reversed(range(12)):
            p=previous_period(period,months)
            if p is None:
                continue
            if p in trend:
                check_metrics(trend[p])
                points.append(_point(p,trend[p]))
            else:
                points.append({"period":p,"metrics":None})
        comp={}
        for label,n in (("mom",1),("yoy",12)):
            p=previous_period(period,n)
            prior=conn.execute("SELECT currency,basis FROM scopes WHERE entity=? AND period=?",(entity,p)).fetchone() if p else None
            pv=_metric_view(conn,entity,p) if prior and prior["currency"]==s["currency"] and prior["basis"]==s["basis"] else {}
            comp[label]={"revenue_growth":_growth(v["revenue"],pv.get("revenue")),
                         "net_income_growth":_growth(v["net_income"],pv.get("net_income")),
                         "period":p if pv else None}
        refs={r["metric"]:r["source_ref"] for r in conn.execute("SELECT metric,source_ref FROM monthly_metric WHERE entity=? AND period=?",(entity,period))}
        return {"scope":{k:s[k] for k in ("entity","period","currency","basis","source_kind","loaded_at","detail_available")},
                "current":_point(period,v),"trend":points,"comparisons":comp,"source_refs":refs}


def drilldown(db,entity,period,metric,offset=0,limit=50):
    if metric not in METRICS or not ENTITY.fullmatch(entity) or not PERIOD.fullmatch(period) or not 0<=offset<=10_000_000 or not 1<=limit<=100:
        raise DataError("invalid drilldown query")
    with closing(readonly(Path(db))) as conn:
        conn.execute("BEGIN")
        s=conn.execute("SELECT * FROM scopes WHERE entity=? AND period=?",(entity,period)).fetchone()
        m=conn.execute("SELECT value_cents,source_ref FROM monthly_metric WHERE entity=? AND period=? AND metric=?",(entity,period,metric)).fetchone()
        if not s or not m:
            raise DataError("scope or metric unavailable")
        cats=METRIC_CATEGORIES[metric]; marks=",".join("?" for _ in cats)
        rows=[];total=0
        if s["detail_available"]:
            params=(entity,period,*cats)
            total=conn.execute(f"SELECT COUNT(*) FROM export_detail WHERE entity=? AND period=? AND category IN ({marks})",params).fetchone()[0]
            for r in conn.execute(f"""SELECT record_id,record_kind,account_code,category,natural_cents,source_ref FROM export_detail
                WHERE entity=? AND period=? AND category IN ({marks}) ORDER BY category,record_id LIMIT ? OFFSET ?""",
                (*params,limit,offset)):
                contribution=-r["natural_cents"] if metric=="net_income" and r["category"] in {"COGS","OPEX","OTHER_EXPENSE"} else r["natural_cents"]
                rows.append({k:r[k] for k in ("record_id","record_kind","account_code","category","source_ref")}|
                            {"contribution":money(contribution)})
        return {"metric":metric,"value":money(m["value_cents"]),"source_ref":m["source_ref"],
                "source_kind":s["source_kind"],"currency":s["currency"],"detail_available":bool(s["detail_available"]),
                "rows":rows,"total":total,"offset":offset,"limit":limit}


def explain(db):
    with closing(readonly(Path(db))) as conn:
        return [r[3] for r in conn.execute("""EXPLAIN QUERY PLAN SELECT period,metric,value_cents FROM monthly_metric
                  WHERE entity=? AND period BETWEEN ? AND ? ORDER BY period,metric""",("example","2025-01","2025-12"))]


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version",action="version",version="%(prog)s 1.0.0")
    subs=parser.add_subparsers(dest="command",required=True)
    for name in ("load-snapshot","load-export"):
        p=subs.add_parser(name)
        p.add_argument("--db",required=True,type=Path)
        p.add_argument("--replace",action="store_true")
        if name=="load-snapshot":
            p.add_argument("--snapshot",required=True,type=Path)
            p.add_argument("--source",required=True,choices=("export","sync"))
        else:
            p.add_argument("--detail",required=True,type=Path)
            p.add_argument("--mapping",required=True,type=Path)
            p.add_argument("--control",required=True,type=Path)
    p=subs.add_parser("explain");p.add_argument("--db",required=True,type=Path)
    p=subs.add_parser("serve");p.add_argument("--db",required=True,type=Path);p.add_argument("--port",type=int,default=8765)
    args=parser.parse_args(argv)
    try:
        if args.command=="load-snapshot":
            result=ingest(args.db,args.snapshot,args.source,args.replace)
        elif args.command=="load-export":
            result=ingest(args.db,args.control,"export",args.replace,args.detail,args.mapping)
        elif args.command=="explain":
            print("\n".join(explain(args.db)))
            return 0
        else:
            if __package__:
                from .dashboard_server import serve
            else:
                from dashboard_server import serve
            serve(args.db,args.port)
            return 0
        print("INGESTION COMPLETE:",json.dumps(result,sort_keys=True))
        return 0
    except (DataError,OSError,sqlite3.Error) as exc:
        print(f"ERROR: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
