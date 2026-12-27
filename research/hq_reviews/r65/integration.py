"""Совместная проверка прогноза на фиксированных долях и двух искусственных счетов"""
from collections import Counter
import csv
from fractions import Fraction as F
from hashlib import sha256
from importlib.util import module_from_spec,spec_from_file_location
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
HQ=HERE.parent
OLD=HQ/"r64"
R=OLD/"results"
sys.path.insert(0,str(OLD))
import practice


def read(path):
    with path.open(newline="",encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write(path,rows):
    with path.open("x",newline="",encoding="utf-8") as file:
        out=csv.DictWriter(file,fieldnames=list(rows[0]),lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def role(name):
    spec=spec_from_file_location("joint64_"+name,R/name/"adapter.py")
    mod=module_from_spec(spec)
    sys.modules[spec.name]=mod
    spec.loader.exec_module(mod)
    return mod


def forecasts(out):
    astra=role("astra")
    base=HQ/"r58/results/astra/output"
    levels=read(R/"astra/output/levels.csv")
    pairs=read(R/"astra/output/pairs.csv")
    assets=read(R/"astra/output/assets.csv")
    fields=("growth_bp","mean_bp","drag_bp")
    indexed={(r["signal"],r["interp"],r["method"]):r for r in levels}
    assert len(indexed)==len(levels)==48 and len(pairs)==24 and len(assets)==384
    err=F(2,10**24)
    tested=set()
    for r in read(base/"summary.csv"):
        key=r["signal"],r["interp"],r["method"]
        assert key not in tested
        file=base/r["file"]
        assert sha256(file.read_bytes()).hexdigest()==r["file_sha256"]
        with file.open(newline="",encoding="utf-8") as src:
            ids,*matrix=csv.reader(src)
        reply=astra.process(dict(signal=key[0],interp=key[1],method=key[2],ids=ids,matrix=matrix))
        assert reply["status"]=="OK" and all(reply[k]==indexed[key][k] for k in fields),key
        tested.add(key)
    assert tested==set(indexed)
    notes=[]
    for row in pairs:
        key=(row["signal"],row["interp"])
        before=indexed[key+("history",)]
        after=indexed[key+("boosted_market",)]
        for k in fields:
            assert abs(F(after[k])-F(before[k])-F(row[k]))<=err
        assert abs(F(row["growth_bp"])-F(row["mean_bp"])+F(row["drag_bp"]))<=err
        contributions=[a for a in assets if (a["signal"],a["interp"])==key]
        assert len({a["security_id"] for a in contributions})==len(contributions)==16
        for k in fields:
            assert abs(sum(F(a[k]) for a in contributions)-F(row[k]))<=9*err
        assert before["entry_bp"]==after["entry_bp"]
        notes.append({k:row[k] for k in ("signal","interp",*fields,"reversal","top","growth_stable")})
    write(out/"forecasts.csv",notes)
    return Counter((r["interp"],r["growth_sign"]) for r in pairs)


def panel(out):
    marks=read(OLD/"panel/signals.csv")
    closes=read(OLD/"panel/next.csv")
    keys=lambda row:(row["signal"],row["security_id"])
    mp={keys(r):r for r in marks}
    cp={keys(r):r for r in closes}
    thresholds={keys(r):r for r in read(R/"sol_1/output/issue_thresholds.csv") if r["bps"]=="1"}
    costs=read(R/"sol_4/output/buffer_observations.csv")
    indexed={(keys(r),r["side"]):r for r in costs}
    assert set(mp)==set(cp)==set(thresholds) and len(mp)==len(marks)==len(closes)==192
    assert len(indexed)==len(costs)==384
    rows=[]
    for key,r in mp.items():
        first=cp[key]
        threshold=thresholds[key]
        assert threshold["price_cents"]==r["mark_cents"]
        d=dict(signal=key[0],security_id=key[1],price_cents=r["mark_cents"],
               capital_one_bp_cents=threshold["exact_min_capital_cents"])
        for side in ("buy","sell"):
            w=indexed[key,side]
            assert w["mark_cents"]==r["mark_cents"] and w["close_cents"]==first["close_cents"]
            assert w["date"]==first["date"] and w["status"]==first["status"]
            d[side+"_bp"]=w["min_buffer_bp"] if w["status"]=="OK" else "UNKNOWN"
        rows.append(d)
    write(out/"price_lot.csv",rows)

def run(model,missing=False):
    example=practice.Example()
    rows=[]
    calls=[]
    def day(signal,date):
        assert rows[-1]["kind"]=="decision" or rows[-1]["signal"]==signal
        if rows[-1]["kind"]=="decision":
            assert rows[-1]["date"]==signal and "packet" in rows[-1]
        calls.append(date)
        actions,prices=example.session(signal,date)
        if missing and date==example.days[100]:
            prices["closes"]=[]
        return actions,prices
    decision,ledger,rights,close=[role("sol_"+str(i)) for i in range(1,5)]
    result=ledger.drive(model,example.windows,example.at_signal,day,decision.process,
                        rights.process,close.process,rows.append)
    if missing:
        assert result["status"] in ("UNKNOWN","STOP") and calls==example.days[:101],result["issues"]
        assert result["transitions"]==100 and result["last_common"]==example.days[99]
        return rows,result
    assert result["status"]=="OK" and result["transitions"]==252 and result["decisions"]==12,result["issues"]
    assert calls==example.days and Counter(r["kind"] for r in rows)==dict(session=252,decision=12)
    return rows,result

def amount(values):
    return sum(v["amount_micro"] for v in values)


def controls(model):
    journal,end=run(model)
    if model=="E":
        truncated,status=run(model,True)
        assert status["status"]=="UNKNOWN" and truncated[-1]["kind"]=="stop"
        assert journal[:len(truncated)-1]==truncated[:-1]
    expected={r["signal"]:r for r in read(R/"sol_2/output/windows.csv")
              if r["calendar"]=="standard" and r["model"]==model}
    summaries=[]
    previous=None
    for row in journal:
        date,signal=row["date"],row["signal"]
        account=row["request"]["account"]
        if previous is not None:
            assert account==previous
        if row["kind"]=="decision":
            packet=row["packet"]
            assert 0<=packet["reserve_micro"]<=account["cash_micro"]
            assert model!="C" or not packet["orders"]
            totals=Counter(orders=len(packet["orders"]),open_nav_micro=account["nav_micro"],
                           reserve_micro=packet["reserve_micro"])
            previous=account
            continue
        assert row["request"]["orders"]==(packet["orders"] if not totals["transitions"] else [])
        answer=row["response"]
        step=answer["advance"]
        close=step["account"]
        fills=answer["market"]["fills"]
        earned=answer["income"]["earned"]
        paid=answer["income"]["paid"]
        today=[p for p in account["unsettled"] if p["release"]==date]
        assert sorted(p["security_id"] for p in paid)==sorted(
            p["security_id"] for p in account["rights"] if p["planned"]==date)
        for event in earned:
            assert event["amount_micro"]==account["stock"].get(event["security_id"],0)*500000
        purchases=sales=0
        for f in fills:
            n=f["filled"]
            gross=abs(n)*f["price_cents"]*10000
            assert f["fee_micro"]*10000==gross*3
            if n>0:
                purchases+=gross+f["fee_micro"]
            elif n<0:
                sales+=gross-f["fee_micro"]
            if f["required_exit"]:
                assert f["security_id"] not in close["stock"] and n<0
                totals["exits"]+=1
        assert purchases<=account["cash_micro"]+amount(today)
        assert close["cash_micro"]==account["cash_micro"]+amount(today)-purchases+amount(paid)
        assert amount(close["unsettled"])==amount(account["unsettled"])+sales-amount(today)
        assert amount(close["rights"])==amount(account["rights"])+amount(earned)-amount(paid)
        equity=sum(n*close["marks_cents"][sid]*10000 for sid,n in close["stock"].items())
        assert close["nav_micro"]==equity+close["cash_micro"]+amount(close["rights"])+amount(close["unsettled"])
        assert close["nav_micro"]-account["nav_micro"]==step["price_micro"]+amount(earned)-step["cost_micro"]
        totals.update(transitions=1,fees_micro=step["cost_micro"],earned_micro=amount(earned),
                      paid_micro=amount(paid),released_micro=amount(today),earned=len(earned),paid=len(paid))
        previous=close
        if date==expected[signal]["last_session"]:
            details=dict(model=model,signal=signal,date=date,
                         **{k:totals[k] for k in ("open_nav_micro","transitions","orders","reserve_micro",
                            "exits","earned","paid","fees_micro","earned_micro","paid_micro","released_micro")},
                         end_nav_micro=close["nav_micro"],end_cash_micro=close["cash_micro"],
                         end_rights_micro=amount(close["rights"]),end_pending_micro=amount(close["unsettled"]))
            assert all(str(v)==expected[signal][k] for k,v in details.items() if k in expected[signal]),date
            summaries.append(details)
    assert end["account"]==previous and len(summaries)==12
    assert sum(r["earned"] for r in summaries)==23 and sum(r["paid"] for r in summaries)==22
    assert sum(r["exits"] for r in summaries)==(11 if model=="E" else 0)
    assert len(previous["rights"])==1 and previous["rights"][0]["planned"]=="2021-01-08"
    return summaries


if __name__=="__main__":
    out=Path(sys.argv[1])
    out.mkdir()
    print("MATCH 48 forecasts",forecasts(out))
    panel(out)
    controls_both=controls("E")+controls("C")
    write(out/"controls.csv",controls_both)
    print("MATCH 192 price pairs, 24 decisions, 504 transitions, cut on missing close")
