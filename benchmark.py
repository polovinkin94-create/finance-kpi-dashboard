"""Repeatable local benchmark; prints counts/timings/query plans, never financial values."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

if __package__:
    from .finance_kpi import dashboard_data, explain, ingest, scope_list
else:
    from finance_kpi import dashboard_data, explain, ingest, scope_list
if __package__:
    from .generate_demo import generate
else:
    from generate_demo import generate


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True,help="New local directory, outside public repo for generated data")
    p.add_argument("--rows",type=int,default=120000)
    p.add_argument("--queries",type=int,default=50)
    p.add_argument("--seed",default="benchmark-fixtures")
    a=p.parse_args()
    if not 1<=a.queries<=10000:
        p.error("queries must be between 1 and 10000")
    t=perf_counter()
    records,scopes=generate(a.out,a.rows,a.seed,months=13,entities=2)
    generation=perf_counter()-t
    db=a.out/"model.db"
    t=perf_counter()
    r=ingest(db,a.out/"control.csv","export",detail=a.out/"detail.csv",mapping=a.out/"mappings.csv")
    ingestion=perf_counter()-t
    if r["loaded"]!=scopes or r["input_detail_records"]!=records:
        raise RuntimeError("benchmark data population differs from requested generated inputs")
    candidates=scope_list(db)
    durations=[]
    for i in range(a.queries):
        scope=candidates[i%len(candidates)]
        t=perf_counter()
        view=dashboard_data(db,scope["entity"],scope["period"])
        if view["scope"]["period"]!=scope["period"]:
            raise RuntimeError("benchmark query scope mismatch")
        durations.append((perf_counter()-t)*1000)
    result={"detail_records":records,"monthly_scopes":scopes,
            "generation_seconds":round(generation,3),"ingestion_seconds":round(ingestion,3),
            "dashboard_queries":len(durations),"dashboard_median_ms":round(median(durations),3),
            "warehouse_bytes":db.stat().st_size,"query_plan":explain(db)}
    try:
        import resource
        result["process_peak_rss_platform_units"]=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except ImportError:
        pass
    print(json.dumps(result,indent=2,sort_keys=True))


if __name__=="__main__":
    main()
