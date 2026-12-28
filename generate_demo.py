"""Create fictional normalized detail and independent monthly report-control files locally."""
from __future__ import annotations
import argparse
import csv
import random
import sys
import tempfile
from pathlib import Path

if __package__:
    from .finance_kpi import DETAIL_HEADERS, MAPPING_HEADERS, SNAPSHOT_HEADERS, FLOW, ENDING, SIGNS, money
else:
    from finance_kpi import DETAIL_HEADERS, MAPPING_HEADERS, SNAPSHOT_HEADERS, FLOW, ENDING, SIGNS, money

# Names and accounting categories are illustrative, not an actual company chart.
CODES = {category:f"ACCT-{i:02}" for i,category in enumerate(sorted(FLOW|ENDING),1)}


def generate(out:Path, rows=120000, seed=None, months=13, entities=2):
    if not (1<=entities<=50 and 1<=months<=60 and 1<=rows<=5_000_000):
        raise ValueError("unsupported demo dimensions")
    if out.exists() or out.is_symlink() or not out.parent.is_dir():
        raise ValueError("use a new output directory under an existing parent")
    rng=random.SystemRandom() if seed is None else random.Random(seed)
    scopes=entities*months
    category_order=sorted(FLOW)
    def amount():
        return rng.randrange(10**2,10**5)
    with tempfile.TemporaryDirectory(prefix=".kpi-demo-",dir=out.parent) as temp:
        stage=Path(temp)/"inputs";stage.mkdir()
        with (stage/"mappings.csv").open("w",encoding="utf-8",newline="") as f:
            w=csv.writer(f,lineterminator="\n");w.writerow(MAPPING_HEADERS)
            for category in sorted(CODES):
                w.writerow([CODES[category],"FLOW" if category in FLOW else "ENDING",category,SIGNS[category]])
        with (stage/"detail.csv").open("w",encoding="utf-8",newline="") as df,(stage/"control.csv").open("w",encoding="utf-8",newline="") as cf:
            d=csv.writer(df,lineterminator="\n");d.writerow(DETAIL_HEADERS)
            s=csv.writer(cf,lineterminator="\n");s.writerow(SNAPSHOT_HEADERS)
            emitted=0
            for entity_index in range(entities):
                entity=f"DEMO-{entity_index+1:02}";currency="USD" if entity_index%2==0 else "EUR"
                for month in range(months):
                    idx=entity_index*months+month
                    period=f"{2025+month//12:04}-{month%12+1:02}"
                    count=max(len(FLOW),(rows//scopes)+(idx<rows%scopes))
                    totals={c:0 for c in FLOW|ENDING}
                    for i in range(count):
                        category=category_order[i%len(category_order)]
                        # Synthetic variation includes legitimate contra movements.
                        v=amount()
                        if category=="REVENUE":
                            v*=3
                        if rng.randrange(12)==0:
                            v=-v
                        totals[category]+=v
                        emitted+=1
                        rid=f"F-{idx:04}-{i:08}"
                        d.writerow([entity,period,currency,"ACCRUAL",rid,"FLOW",CODES[category],
                                    money(v*SIGNS[category]),f"SYNTHETIC-DETAIL:{rid}"])
                    # Fictional ending balances use the scale of monthly activity, not a
                    # cash/retained-earnings rollforward or an inference from revenue.
                    # Independent draws represent illustrative month-end snapshots.
                    activity=max(abs(totals[c]) for c in FLOW)
                    scale=max(activity,1)
                    ranges={"CASH":(70,130),"AR":(45,85),"OTHER_CURRENT_ASSETS":(10,25),
                            "NONCURRENT_ASSETS":(55,130),"AP":(18,36),
                            "OTHER_CURRENT_LIABILITIES":(15,30),"NONCURRENT_LIABILITIES":(20,50)}
                    for cat,(low,high) in sorted(ranges.items()):
                        totals[cat]=max(1,scale*rng.randint(low,high)//100)
                    assets=(totals["CASH"]+totals["AR"]+totals["OTHER_CURRENT_ASSETS"]+totals["NONCURRENT_ASSETS"])
                    liabilities=(totals["AP"]+totals["OTHER_CURRENT_LIABILITIES"]+totals["NONCURRENT_LIABILITIES"])
                    totals["EQUITY"]=assets-liabilities
                    for i,cat in enumerate(sorted(ENDING)):
                        rid=f"B-{idx:04}-{i:04}";emitted+=1
                        d.writerow([entity,period,currency,"ACCRUAL",rid,"ENDING",CODES[cat],
                                    money(totals[cat]*SIGNS[cat]),f"SYNTHETIC-ENDING:{rid}"])
                    # Separate report-control calculation; loader independently groups SQL detail.
                    report={"revenue":totals["REVENUE"],"cogs":totals["COGS"],"opex":totals["OPEX"],
                            "other_income":totals["OTHER_INCOME"],"other_expense":totals["OTHER_EXPENSE"],
                            "net_income":totals["REVENUE"]-totals["COGS"]-totals["OPEX"]+totals["OTHER_INCOME"]-totals["OTHER_EXPENSE"],
                            "cash":totals["CASH"],"ar":totals["AR"],"ap":totals["AP"],
                            "current_assets":assets-totals["NONCURRENT_ASSETS"],
                            "current_liabilities":liabilities-totals["NONCURRENT_LIABILITIES"],
                            "total_assets":assets,"total_liabilities":liabilities,"total_equity":totals["EQUITY"]}
                    for metric,v in report.items():
                        s.writerow([entity,period,currency,"ACCRUAL",metric,money(v),f"SYNTHETIC-REPORT:{entity}:{period}:{metric}"])
        if out.exists() or out.is_symlink():
            raise ValueError("output already exists")
        stage.rename(out)
    return emitted,scopes


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--rows",type=int,default=120000,help="Approximate count of flow records, additional ending records")
    p.add_argument("--seed",help="Optional reproducible local demonstration seed")
    p.add_argument("--months",type=int,default=13)
    p.add_argument("--entities",type=int,default=2)
    a=p.parse_args(argv)
    try:
        records,scopes=generate(a.out,a.rows,a.seed,a.months,a.entities)
    except (ValueError,OSError) as exc:
        print(f"ERROR: {exc}",file=sys.stderr);return 2
    print(f"FICTIONAL INPUTS: {records:,} detail records across {scopes} monthly entity scopes")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
