"""Точные проверки на вымышленных примерах R76"""
from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import csv
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r76"
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
START = 100_000_000_000
MASSES = (1, 4, 4)


def need(ok, *msg):
    if not ok:
        raise ValueError(msg)


def module(role, old=False):
    base = (OLD.parent/"r75" if old else OLD) / "results" / role
    spec = importlib.util.spec_from_file_location(base.parent.parent.name + "_" + role, base / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    if old:
        return mod.process
    example = json.loads((base / "output/example.json").read_bytes())
    original = deepcopy(example["request"])
    response = mod.process(example["request"])
    need(example["response"] == response and example["request"] == original, "example", role)
    return mod.process


def call(services, role, op, expected="OK", **kwargs):
    request = dict(op=op, **kwargs)
    original = deepcopy(request)
    answer = services[role](request)
    need(request == original, "mutation", role)
    need(json.loads(json.dumps(answer, allow_nan=False)) == answer, "json", role)
    need(answer["status"] == expected, role, expected, answer.get("reason", ""))
    if expected != "OK":
        need(answer.get("reason"), "reason", role)
    return answer


def save(out, name, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


U = 10**6
BEGIN = "2019-12-31"


def inputs(days,model,j):
    # Исходные синтетические записи заданы явно. Ни решения, ни торгового расчета
    first = {}
    for signal,day in days:
        first.setdefault(signal,day)
    samples = list(first.items())
    switch = samples[6]
    order = []
    def add(occurrence,number,q,fill,signal_c,close_c,limit_c):
        signal,day = occurrence
        order.append(dict(signal=signal,date=day,security_id=f"SYNTHETIC_{number:02}",
                          change=q,filled=fill,mark_cents=signal_c,price_cents=close_c,
                          limit_cents=limit_c,fee_micro=3*abs(fill)*close_c))
    add(samples[0],1,1000,1000,4900,5000,5145)
    add(samples[0],2,5,0,5000,5300,5250)
    add(switch,1,-1000,-1000,5100,5100,4845)
    add(switch,3,1000,1000,4900,5000,5145)
    finish = {"H":(-3000,2000,6000),"B":(-12000,5000,10000),"M":(-1000,1000,1000)}[model][j]
    dates = [d for _,d in days]
    # Две одинаковые вершины, затем провал, восстановление и смена выпуска
    prices = {dates[3]:2000,dates[5]:-5000,dates[7]:4000,dates[-1]:finish}
    earned = {dates[2]:300, dates[-2]:100}
    paid = {dates[9]:300}
    trade = {samples[0][1]:(50000,0),switch[1]:(50000,51000)}
    exposure,series,claims = [],[],[]
    for i,day in enumerate(dates):
        buy,sell = trade.get(day,(0,0))
        motion = sum(n for d,n in prices.items() if d<=day)
        income = sum(n for d,n in earned.items() if d<=day)
        out = sum(n for d,n in paid.items() if d<=day)
        fee_to_date = 15_000_000 if day<switch[1] else 45_300_000
        nav = START+U*(motion+income)-fee_to_date
        equity = U*(50000+motion if day<switch[1] else 50000+motion-1000)
        exposure.append(dict(date=day,nav_micro=nav,equity_micro=equity,largest_micro=equity,
                             buy_micro=buy*U,sell_micro=sell*U))
        series.append(dict(date=day,nav_micro=nav,price_micro=prices.get(day,0)*U,
                           earned_micro=earned.get(day,0)*U,cost_micro=(buy+sell)*300))
        claims.append(dict(date=day,earned_micro=earned.get(day,0)*U,paid_micro=paid.get(day,0)*U,
                           rights_micro=(income-out)*U,nav_micro=nav))
    return (exposure,series,claims,order)


def combine(api,days,model,j,records):
    params = dict(model=model,regime=str(j),complete=True)
    ops = ("exposure","drawdown","claims","execution_cost")
    results = [call(api,"sol_"+str(i),op,**params,rows=rows)
               for i,(op,rows) in enumerate(zip(ops,records,strict=True),1)]
    e,s,c,x = results
    exp,nav,claims,orders=records
    need(e["gross_micro"]==x["gross_micro"]==e["buy_micro"]+e["sell_micro"],"turnover")
    need(s["cost_micro"]==x["fee_micro"] and s["cost_micro"]*10000==3*x["gross_micro"],"fee")
    need(s["earned_micro"]==c["earned_micro"]==c["paid_micro"]+c["terminal_rights_micro"],"rights")
    need(s["terminal_micro"]==START+s["price_micro"]+s["earned_micro"]-s["cost_micro"],"nav")
    need(F(x["drift_bp"]) == F(x["drift_micro"]*10000,x["base_micro"]),"relative drift")
    need(F(x["cost_bp"])==F((x["drift_micro"]+x["fee_micro"])*10000,START),"signal cost")
    need(x["submitted"]==x["fills"]+x["rejected"]==len(orders),"orders")
    need(F(c["omission_bp"])==F(c["terminal_rights_micro"]*10000,START),"omit")
    points = [(BEGIN,START)]+[(r["date"],r["nav_micro"]) for r in nav]
    dd,peak,trough = F(0),None,None
    for i,(d,value) in enumerate(points):
        maximum,last = max((u,k) for k,u in points[:i+1])
        loss = F(10000*(maximum-value),maximum)
        if loss>dd:
            dd,peak,trough = loss,last,d
    recover = next((d for d,v in points if trough and d>trough and v>=dict(points)[peak]),None)
    need((dd,peak,trough,recover)==(F(s["max_drawdown_bp"]),s["peak_date"],s["trough_date"],
                                   s["recovery_date"]),"drawdown",model,j)
    lot_weight = {r["date"]:F(10000*r["equity_micro"],r["nav_micro"]) for r in exp}
    need(s["terminal_micro"]==points[-1][1] and F(e["mean_equity_bp"])==sum(lot_weight.values())/252,
         "calendar")
    signals = list(dict.fromkeys(signal for signal,day in days))
    signal_weight = {BEGIN:F(0)} | {d:lot_weight[d] for d in signals[1:]}
    need(len(signal_weight)==e["signal_closes"]["observations"]==12 and
         sum(v>1000 for v in signal_weight.values())==e["signal_closes"]["issue_days"],"signals")
    need(e["by_signal"][0]["nav_before_micro"]==START and
         e["by_signal"][-1]["nav_before_micro"]==dict(points)[signals[-1]],"signal capital")
    return dict(model=model,regime=j,terminal_micro=s["terminal_micro"],price_micro=s["price_micro"],
                cost_micro=s["cost_micro"],gross_micro=x["gross_micro"],drift_micro=x["drift_micro"],
                rejected=x["rejected"],earned_micro=c["earned_micro"],paid_micro=c["paid_micro"],
                terminal_rights_micro=c["terminal_rights_micro"],drawdown_bp=str(dd),peak=peak,
                trough=trough,recovery=recover,weight_at_first_bp="0",
                weight_at_last_signal_bp=str(lot_weight[days[-1][0]]),mean_equity_bp=e["mean_equity_bp"])


def check_books(vectors, books, case):
    need(set(books) == set(vectors), "books")
    rows = []
    for model,values in vectors.items():
        book = books[model]
        units = [v for v,w in zip(values,MASSES,strict=True) for _ in range(w)]
        n = units.count(None)
        losses = sorted(START-v for v in units if v is not None)
        row = dict(sample=case,model=model,missing_mass=str(F(n,9)))
        need(book["missing_mass"] == row["missing_mass"], model,"mass")
        for field,cut in (("p10",10_000*U),("p25",25_000*U)):
            hits = sum(loss>cut for loss in losses)
            low,high = str(F(hits,9)),str(F(hits+n,9))
            need(book[field] == [low,high], model,field)
            row[field+"_low"],row[field+"_high"] = low,high
        # При весах в девятых один исход уже тяжелее всей хвостовой массы
        tail = gain = growth = None
        if not n:
            tail = losses[-1]
            gain = str(F(-sum(losses),9))
            with localcontext() as ctx:
                ctx.prec = 65
                growth = str(round(sum((D(v)/START).ln() for v in units)*10000/9,6))
        verdict = "FAIL" if F(row["p25_low"]) else "UNKNOWN" if n else "PASS"
        expected = dict(var95_micro=tail,es95_micro=tail,expected_gain_micro=gain,
                        expected_log_bp=growth,verdict=verdict)
        for key,value in expected.items():
            need(book[key] == value,case,model,key)
        rows.append(row | expected)
    return rows


def logs(api,prior,vectors,case):
    current = call(api,"astra","log_attribution",terminal_micro=vectors)["pairs"]
    risk = call(prior,"astra","annual_risk",terminal_micro=vectors,valid_common=True)
    books = check_books(vectors,risk["books"],case)
    previous = risk["pairs"]
    data=[]
    for name,p in current.items():
        x,y = [vectors[k] for k in name.split("-")]
        need(p["expected_log_diff_bp"]==previous[name]["expected_log_diff_bp"],name,"joint mean")
        with localcontext() as ctx:
            ctx.prec = 65
            full = None not in x + y
            ratios = [(D(a) / b).ln() * 10000 if None not in (a,b) else None
                      for a,b in zip(x,y,strict=True)]
            if full:
                avg = sum(w*r for w,r in zip(MASSES,ratios,strict=True))/9
                need(D(p["expected_log_diff_bp"]) == round(avg,6), name, "mean")
            for j,r in enumerate(ratios):
                if r is not None:
                    need(D(p["log_bp"][j]) == round(r,6) and
                         D(p["contribution_bp"][j]) == round(r*MASSES[j]/9,6),name,j,"log")
                else:
                    need(p["log_bp"][j] is p["contribution_bp"][j] is None,name,j,"unknown")
                threshold = None
                if full:
                    other = (avg*9 - r*MASSES[j]) / (9-MASSES[j])
                    if other*r < 0:
                        threshold = str(round(other/(other-r),12))
                need(p["critical_mass"][j] == threshold,name,j,"threshold")
        for j in range(3):
            delta = None if None in (x[j],y[j]) else x[j]-y[j]
            need(delta==p["diff_micro"][j],name,"gap")
            data.append(dict(pair=name,regime=j,diff_micro=p["diff_micro"][j],log_bp=p["log_bp"][j],
                             contribution_bp=p["contribution_bp"][j],critical=p["critical_mass"][j],
                             expected_log_diff_bp=p["expected_log_diff_bp"],missing_mass=p["missing_mass"]))
    return data,books


def main(out):
    api = {role:module(role) for role in ROLES}
    prior = dict(astra=module("astra",True))
    with (OLD.parent/"r71/layout/sessions.csv").open(newline="",encoding="utf-8") as f:
        dates = [(r["signal"],r["date"]) for r in csv.DictReader(f)]
    need(len(dates)==252 and len({s for s,d in dates})==12,"days")
    states = []
    values = {m:[] for m in "HBM"}
    for m in "HBM":
        for j in range(3):
            row = combine(api,dates,m,j,inputs(dates,m,j))
            states.append(row)
            values[m].append(row["terminal_micro"])
    comparisons,full_books = logs(api,prior,values,"complete")
    for k in ("log_bp","contribution_bp","expected_log_diff_bp"):
        for j in range(3):
            group = {r["pair"]:D(r[k]) for r in comparisons if r["regime"]==j}
            need(abs(group["B-M"]-group["B-H"]-group["H-M"])<=D("0.000001"),k)
    partial = deepcopy(values)
    partial["M"][1] = None
    limited,partial_books = logs(api,prior,partial,"M1_missing")
    need(all(r["expected_log_diff_bp"] is None and F(r["missing_mass"])==F(4,9)
             for r in limited if r["pair"]!="B-H"),"missing")
    out.mkdir()
    for name,rows in (("states",states),("comparisons",comparisons),("limited",limited),
                      ("books",full_books+partial_books)):
        save(out,name,rows)
        print("MATCH",name,len(rows))
    print("SYNTHETIC. 0 granted commands and 0 portfolio runs")


if __name__=="__main__":
    main(Path(sys.argv[1]))
