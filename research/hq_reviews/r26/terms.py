"""Сверка ранее сохраненных сумм, без исправления источника или признания платежа"""
from datetime import datetime
import argparse
from fractions import Fraction as F
from pathlib import Path
import sys
import tempfile
import pyarrow.parquet as pq

sys.path.insert(0,str(Path(__file__).resolve().parent))
from accept import A, B, ROOT, HERE, KEY, index, read, write, need, sha

FILES = {
    "correction":"s04_close_acceptance/dividend_corrections.parquet",
    "continuity":"s04_cash_continuity/cash_overlay.csv",
    "r3":"s04_evidence_r3/cash/cash_overlay.csv",
    "previous":"s04_close_acceptance/dividend_terms.csv",
    "d20":"individual_d20/dividend_register.csv",
}
SRC = {name:ROOT/"research"/path for name,path in FILES.items()}


def build(dest,gaps):
    write(dest/"sources.csv",[dict(name=k,path=p.relative_to(ROOT).as_posix(),sha256=sha(p)) for k,p in SRC.items()])
    key = ("date","security_id")
    queue = [g for g in gaps if g["reason"]=="CASH_FAILURE"]
    ids = {r["security_id"] for r in queue}
    prices = index(read(A/"closes.csv"),KEY)
    events = index(read(B/"events.csv"),KEY)
    raw = pq.read_table(SRC["correction"],filters=[
        ("signal_date",">=",datetime(2019,12,31)),("signal_date","<=",datetime(2020,11,30)),
        ("date",">",datetime(2019,12,31)),("date","<=",datetime(2020,12,30)),
        ("security_id","in",sorted(ids))]).to_pylist()
    for r in raw:
        r["signal"] = r["signal_date"].date().isoformat()
        r["date"] = r["date"].date().isoformat()
    corrected = index(raw,KEY)
    extra = {n:index([r for r in read(SRC[n]) if r["security_id"] in ids and
                  "2020-01-01"<=r["date"]<="2020-12-30"],key) for n in ("continuity","r3")}
    d20 = index([r for r in read(SRC["d20"]) if r["security_id"] in ids and
                 "2020-01-01"<=r["ex_date"]<="2020-12-30"],("ex_date","security_id"))
    legacy = [r for r in read(SRC["previous"]) if "2020-01-01"<=r["event_date"]<="2020-12-30"
              and r["event_type"]=="dividends"]
    rows = []
    for g in queue:
        s,d,i = k = tuple(g[name] for name in KEY)
        sym = g["symbol"]
        q,e = prices[k],events[k]
        need(q["source_status"]=="conditional_nominal_vendor_close" and F(q["source_close_usd"])>0
             and q["basis_failure"]=="false" and F(q["share_factor_from_anchor"])==1
             and e["event_type"]=="dividends" and e["cash_failure"]=="True",k)
        data = []
        if k in corrected:
            r = corrected[k]
            need(r["source_symbol"]==sym and r["v1_security_id"]==e["v1_security_id"] and
                 r["event_type"]=="dividends" and r["cash_failure"] is False and r["basis_failure"] is False,k)
            data.append(("correction",str(r["cash_usd"]),r["payable_on"].date().isoformat()))
        for name,table in extra.items():
            if (d,i) in table:
                r = table[d,i]
                need(r["symbol"]==sym,k)
                data.append((name,r["amount_usd"],r["pay_date"]))
        need(data,"no candidate",k)
        source,value,pay = data[0]
        if (d,i) in d20:
            row = d20[d,i]
            need(row["symbol"]==sym and row["currency"]=="USD",k)
            data.append(("d20",row["gross_per_historical_share"],row["scheduled_pay_date"]))
        need(all(F(x)==F(value)>0 and y==pay>=d for _,x,y in data),"terms conflict",k)
        old = [r for r in legacy if r["source_symbol"]==sym and r["pay_date"]==pay
               and F(r["amount_or_ratio"])==F(value)]
        need(len(old)<=1,k)
        other = old[0]["event_date"] if old else ""
        different = bool(other and other!=d)
        rows.append(dict(signal=s,date=d,security_id=i,symbol=sym,
                 possible=g["action_needed_possible"],source=source,
                 amount_usd=value,scheduled_date=pay,source_close_usd=q["source_close_usd"],
                 d20_match=int((d,i) in d20),previous_date=other,
                 status="EX_DATE_CONFLICT" if different else "CANDIDATE"))
    need(len(rows)==13,"cash keys")
    write(dest/"candidates.csv",rows)
    print("CANDIDATES",len(rows),"possible",sum(int(r["possible"]) for r in rows),
          "date conflicts",sum(r["status"]=="EX_DATE_CONFLICT" for r in rows))


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        target = args.out or Path(tmp)
        build(target,read((args.out or HERE/"inputs")/"gaps.csv"))
        if not args.out:
            for file in target.iterdir():
                need(sha(file)==sha(HERE/"inputs"/file.name),file.name)
