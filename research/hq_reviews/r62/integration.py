"""Совместная приемка R61, на реальных данных только статические входы и закрытый допуск"""
import csv
from fractions import Fraction as F
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import paired as p
from paired import b,g,require

BASE = p.SOURCE/"results"
Q = (5,50,95)


def source(role, name):
    return BASE/role/"output"/name


def table(role, name):
    with source(role,name+".csv").open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write(out, name, data):
    if name.endswith(".json"):
        (out/name).write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,
                             indent=2,sort_keys=True)+"\n",encoding="utf-8")
    else:
        with (out/name).open("w",newline="",encoding="utf-8") as f:
            writer = csv.DictWriter(f,fieldnames=data[0],lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)


def loss(q,y,level):
    return (y-q)*(F(level,100)-(y<q))


def forecasts(out):
    panel = table("astra","panel")
    scores = table("astra","losses")
    require(len(panel)==len(scores)==192 and len({(r["signal"],r["security_id"]) for r in panel})==192,
            "PANEL")
    totals = []
    for row,saved in zip(panel,scores,strict=True):
        require(all(row[k]==saved[k] for k in ("signal","security_id","status")),"ORDER")
        if not row["exit"]:
            require(row["month"]=="2020-12" and not row["y_exact"],"NO_EXIT")
            continue
        forecasts = [(F(row[f"history_q{q:02}"]),F(row[f"boosted_market_q{q:02}"])) for q in Q]
        def deltas(y):
            return [loss(bq,y,q)-loss(hq,y,q) for q,(hq,bq) in zip(Q,forecasts)]
        if row["status"]=="OK":
            entry = F(row["entry_usd"])
            y = (F(row["exit_usd"])+F(row["dividends_usd"]))/entry-1
            require(y==F(row["y_exact"]),"OUTCOME")
            values = deltas(y)
            lo = hi = sum(values)/3
            require(lo==F(saved["delta_exact"]),"SCORES")
        else:
            require(row["status"]=="UNKNOWN" and not row["y_exact"],"MISSING")
            values = None
            points = {F(-1)} | {v for pair in forecasts for v in pair if v>=-1}
            endpoints = [sum(deltas(y))/3 for y in points]
            lo,hi = min(endpoints),max(endpoints)
        require((lo,hi)==(F(saved["lower_exact"]),F(saved["upper_exact"])),"SUPPORT")
        totals.append((row["month"],row["security_id"],values,lo,hi))
    require(len(totals)==176 and len({r[1] for r in totals})==54,"SCOPE")
    excluded = table("astra","exclusions")
    checks = [table("astra","comparison")[0],*excluded]
    require(len(checks)==66,"DELETIONS")
    for result in checks:
        scope = result["group"]
        rows = [r for r in totals if scope=="all" or r[int(scope=="security_id")]!=result["removed"]]
        for j,k in ((3,"lower_bp"),(4,"upper_bp")):
            value = sum(r[j] for r in rows)*10000/len(rows)
            require(abs(value-F(result[k]))<=F(1,10**10),k)
    tail = []
    for name in ("all","2020-04","except_2020-04"):
        rows = [r for r in totals if (name=="all" or (r[0]=="2020-04")== (name=="2020-04"))]
        known = [r[2] for r in rows if r[2] is not None]
        for j,q in enumerate(Q):
            avg = sum(v[j] for v in known)*10000/len(known)
            tail.append(dict(period=name,level=q,known=len(known),scheduled=len(rows),
                mean_difference_bp=format(float(avg),".8f"),contribution_to_period_bp=format(float(avg/3),".8f"),
                contribution_to_all_known_bp=format(float(avg*len(known)/(3*174)),".8f")))
    require([r["known"] for r in tail[::3]]==[174,16,158],"COUNT")
    write(out,"attribution.csv",tail)
    return dict(observed=174,unresolved=2,without_exit=16,losses=174*3*2,deletions=len(excluded))


def pair_check(out):
    offers = p.proposals()
    saved = {}
    for path in ("nominal","zero"):
        for row in json.loads(source("sol_3",path+"/proposals.json").read_bytes()):
            saved[path,row["response"]["key"],"event"] = row["response"]
    for row in json.loads(source("sol_4","proposals.json").read_bytes())["proposals"]:
        saved[row["path"],row["proposal"]["key"],"close"] = row["proposal"]
    require(len(saved)==12,"PAIR_INPUTS")
    for item in offers:
        for part in ("event","close"):
            require(item["proposals"][part]==saved.pop((item["path"],item["key"],part)),"PAIR")
    require(not saved,"UNPAIRED")
    issues = table("astra","issues")
    events = {(e["key"].split("/")[0],e["date"],e["key"].split("/")[-1])
              for e in issues if e["reason"]=="dividends/unresolved_cash_amount_or_payment"}
    require(events=={p.identity(r) for r in p.assumptions().values()} and
            sum(e["reason"]=="EXIT/NO_NEXT_EXECUTION" for e in issues)==16,"ISSUES")
    write(out,"joint_proposals.json",offers)
    return dict(pairs=len(offers),applied=0,authorization="NOT_GRANTED")


def pathway(out):
    ledger,report = p.role("sol_2"),p.role("sol_1")
    fake = ledger.load_component("synthetic_example",BASE/"sol_2/synthetic_test.py",{"adapter":ledger})
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        reports = {}
        for path in ("nominal","zero"):
            scoped = [r for r in g.schedule() if r["path"]==path]
            blocked = ledger.run_path(path,scoped,b.Data(path),None,root/(path+"_check"))
            require(blocked["status"]=="STOP" and "NOT_GRANTED" in blocked["issues"][0]["reason"]
                    and not (root/(path+"_check")/"tasks").exists(),"GATE")
            folder = root/path
            result,data,solver = fake.simulate(folder,path)
            require(result["status"]=="OK" and len(data.session_calls)==756 and
                    len(solver.tickets)==36 and result["last_common"]==fake.END,"SYNTHETIC")
            calendar = ([fake.START,*fake.DAYS],{r["signal"]:r["days"][0] for r in fake.slots(path)})
            with patch.object(report,"calendar",return_value=calendar):
                measured = report.measure(folder,fake.END)
            require(measured["status"]=="OK" and measured["last_common"]==fake.END and
                    all(measured["accounts"][m]["transitions"]==252 and
                        measured["accounts"][m]["end_nav_micro"]==result["accounts"][m]["nav_micro"]
                        for m in "HBM"),"MEASURE")
            reports[path] = measured
        comparison = ledger.compare_paths(root/"nominal",root/"zero")
        require(comparison["equal"] and comparison["files_compared"]==12 and
                reports["nominal"]==reports["zero"],"CHANNELS")
        write(out,"synthetic.json",dict(scope="SYNTHETIC_ONLY",comparison=comparison,
                                       measures=reports["nominal"]))
    pilot = report.measure(g.HQ/"r25/pilot/nominal","2020-02-03")
    require(pilot["status"]=="OK","PILOT")
    for row in table("sol_1","books"):
        if row["scope"]=="PILOT_THROUGH_0203":
            book = pilot["accounts"][row["model"]]
            require(all(book[k]==int(row[k]) for k in
                ("transitions","end_nav_micro","gross_turnover_micro","commission_micro")),"PILOT_BALANCES")
    return dict(synthetic_transitions=252,books=3,passes=2,files=12,market_paths=0,annual_calls=0)


def main(out):
    out.mkdir()
    summary = dict(forecast=forecasts(out),proposals=pair_check(out),testing=pathway(out))
    write(out,"summary.json",summary)
    print("MATCH 174 outcomes, 65 exclusions, 6 joint proposals, 2 synthetic paths, real calls 0")


if __name__=="__main__":
    main(Path(sys.argv[1]))
