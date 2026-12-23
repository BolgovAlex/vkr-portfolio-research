"""Какой расчет может потребовать пропущенную цену в модели R26"""
from pathlib import Path
from decimal import Decimal
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))
from research.hq_reviews.r29 import transfer as h

rows, index, emit, require = h.rows, h.index, h.emit, h.require
Z = h.X/"r29"
D = Z/"results"
A = D/"terra_a/output"
KEY = ("signal","date","security_id")
MARK = ("signal","security_id")


def compare_paths():
    result = []
    for path in ("nominal","zero"):
        prices = index([r for r in rows(A/"prices.csv") if r["path"]==path],("signal",))
        issues = [r for r in rows(A/"issues.csv") if r["path"]==path]
        require(len(prices)==12 and len(issues)==44 and all(r["status"]=="UNKNOWN" for r in issues),path)
        result.append((prices,index([r for r in issues if r["scope"]=="price"],KEY),
                       index([r for r in issues if r["scope"]=="signal_mark"],MARK)))
    def payload(r):
        return {k:v for k,v in r.items() if k not in ("path","dataset_commitment")}
    for first,second in zip(*result):
        require(first.keys()==second.keys(),"keys")
        for key,r in first.items():
            require(payload(r)==payload(second[key]),key)
            if "dataset_commitment" in r:
                require(r["dataset_commitment"]!=second[key]["dataset_commitment"],key,"path")
    return result[0]


def run(out):
    prices,missing,absent = compare_paths()
    closes = index(rows(h.R/"results/terra_a/closes.csv"),KEY)
    marks = index(rows(h.R/"results/sol_1/output/marks.csv"),MARK)
    carry = index(rows(h.F/"inputs/carry.csv"),MARK)
    deps = index(rows(Z/"inputs/dependencies.csv"),KEY)
    flags = index(rows(D/"sol_2/output/source_status.csv"),KEY)
    zero = index([r for r in rows(D/"terra_b/output/resolved.csv") if r["case"]=="ZERO"],KEY)
    require(len(closes)==10319 and len(marks)==490 and marks.keys()==carry.keys(),"size")
    require(len(deps)==43 and deps.keys()==flags.keys()==missing.keys()==
            {k for k,r in closes.items() if r["admissible"]!="OK"},"prices")
    require(absent.keys()=={k for k,r in marks.items() if r["admission"]!="CONDITIONAL"}==
            {("2020-11-30","CUSIP.717081103")} and all(not marks[k]["mark_usd"] for k in absent),"mark")
    require(len(zero)==14 and zero.keys()=={k for k,r in flags.items() if r["event"]=="STOP"},"flags")
    gaps, windows = [], []
    for k,r in sorted(deps.items()):
        t,day,sid = k
        c,p = closes[k],carry[t,sid]
        require(c["reason"]==missing[k]["reason"] and c["admissible"]=="UNKNOWN" and not c["admissible_close_usd"],k)
        require(all(r[f]==flags[k][f] for f in flags[k]) and r["event"]==missing[k]["event_source_status"],k)
        require(p["possible_after"]==r["possible_stock"] and p["symbol"]==r["symbol"],k)
        if k in zero:
            require(zero[k]["action"]==r["synthetic_zero_right"] and zero[k]["source_status"]=="STOP",k)
        raw = c["source_close_usd"]
        require((raw and Decimal(raw)>0 and c["cash_failure"]=="true" and c["basis_failure"]=="false")
                or (not raw and p["symbol"]=="PFE"),k)
        require(p["first_close_date"]==prices[t,]["execution"],k)
        gaps.append(dict(signal=t,date=day,security_id=sid,symbol=p["symbol"],execution_day=int(day==p["first_close_date"]),
                         active=p["active"],possible_before=p["possible_before"],possible_after=p["possible_after"],
                         reason=c["reason"],source_close_usd=raw,price=c["admissible"],event=r["event"],
                         synthetic_zero=r["synthetic_zero_right"],authorization=r["authorization"]))
    for w in rows(h.R/"inputs/windows.csv"):
        t = w["signal"]
        g = [r for r in gaps if r["signal"]==t]
        a = prices[t,]
        bad = [k for k in absent if k[0]==t]
        n = sum(k[0]==t for k in marks)
        require(all(w[f]==a[f] for f in ("execution","end","sessions")) and a["authorization"]=="NOT_GRANTED",t)
        require(n==int(w["known"])==int(a["marks_count"]) and len(bad)==int(a["mark_unknown"]),t)
        require(sum(k[0]==t for k in closes)==int(w["daily_keys"])==int(a["closes_count"])
                and len(g)==int(a["close_unknown"]),t)
        windows.append(dict(**w,unknown_marks=len(bad),marks_needed=sum(int(carry[k]["mark_needed"]) for k in bad),
            unknown_closes=len(g),on_execution=sum(r["execution_day"] for r in g),
            on_execution_if_order_possible=sum(r["execution_day"]*max(int(r["possible_before"]),int(r["active"])) for r in g),
            possible_position=sum(int(r["possible_after"]) for r in g),source_stops=sum(r["event"]=="STOP" for r in g)))
    require(len(windows)==12 and sum(bool(r["source_close_usd"]) for r in gaps)==13,"rows")
    emit(out/"gaps.csv",gaps)
    emit(out/"windows.csv",windows)
    print("MATCH 12 windows, 43 missing closes, 1 missing mark, 14 event stops")


if __name__=="__main__":
    run(Path(sys.argv[1]))
