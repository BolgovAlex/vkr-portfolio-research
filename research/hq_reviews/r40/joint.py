"""Сверка R39 на расчетных количествах без торговой ленты"""
from decimal import Decimal as D, localcontext
from fractions import Fraction
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r39.results.sol_1 import run as limits
from research.hq_reviews.r39.results.sol_2 import run as ledger

PRIOR = HERE.parent/"r39"
ROLES = PRIOR/"results"
MODELS = "HBM"
SIGNAL = "2020-02-28"


def check(test, *where):
    if not test:
        raise ValueError(where)


def read(path):
    with path.open(newline="",encoding="utf-8") as file:
        return list(csv.DictReader(file,strict=True))


def index(rows,*names):
    table = {tuple(r[k] for k in names):r for r in rows}
    check(len(rows)==len(table)>0,"keys",names)
    return table


def save(name,rows):
    with name.open("x",newline="",encoding="utf-8") as file:
        w = csv.DictWriter(file,list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def forecasts(out):
    path = ROLES/"astra/output"
    compare = index(read(path/"comparison.csv"),"interpolation")
    obs = index(read(path/"scenarios.csv"),"interpolation","model","local_scenario")
    check(set(compare)=={("separate",),("once",)} and len(obs)==240,"forecasts")
    details = []
    with localcontext() as ctx:
        ctx.prec = 48
        for (scheme,),r in compare.items():
            w = D(625)/12503
            check(r["common"]=="16" and r["weight_exact"]=="625/12503" and
                  abs(16*w-D("0.8")*(1-16*w*D("0.0003")))<D("1e-44"),scheme,"weights")
            mu = {}
            for model in "HB":
                sample = [obs[scheme,model,str(i)] for i in range(1,61)]
                check(all(s["signal"]==SIGNAL and D(s["multiplier"])>0 for s in sample),model,scheme)
                mu[model] = sum(D(s["multiplier"]).ln() for s in sample)*10000/60
            # Множители записаны с округлением до 24 знаков
            diff = mu["B"]-mu["H"]
            check(abs(diff-D(r["b_minus_h_bp"]))<D("1e-19"),scheme,"log growth")
            details.append(dict(interpolation=scheme,h_bp=f"{mu['H']:.10f}",b_bp=f"{mu['B']:.10f}",
                                b_minus_h_bp=f"{diff:.10f}",realized_effect="UNKNOWN"))
    save(out/"forecast.csv",details)


def reconcile_rights(out):
    schedule = read(ROLES/"terra_b/output/schedule.csv")
    events = index(schedule,"model")
    expected = index(read(ROLES/"sol_2/output/bridge.csv"),"mode","model")
    rows = []
    for mode in ("STRICT","KEEP","PLAN_CLOSE"):
        result = index(ledger.bridge(ROOT,[r.copy() for r in schedule],mode),"model")
        check(len(events)==len(result)==3,"FE",mode)
        for m,amount in zip(MODELS,("68.25","0","64.35"),strict=True):
            r = result[m,]
            k = events[m,]
            check(k["session"]=="2020-03-02" and D(k["claim_usd"])==D(amount)
                  and k["actual_credit"]==k["actual_available"]=="UNKNOWN",m,"schedule")
            check({a:str(b) for a,b in r.items()}==expected[mode,m],mode,m,"bridge")
            if mode=="STRICT":
                check(r["status"]=="STOP" and r["nav_delta_usd"]=="UNKNOWN",m,"original stop")
            else:
                change = D(amount) if mode=="PLAN_CLOSE" else D(0)
                check(D(r["cash_after_usd"])-D(r["cash_before_usd"])==
                      D(r["rights_before_usd"])-D(r["rights_after_usd"])==
                      D(r["spendable_delta_next_usd"])==change and
                      D(r["spendable_delta_today_usd"])==D(r["nav_delta_usd"])==0,m,mode,"transfer")
            rows.append(r)
    save(out/"fe.csv",rows)

def full_check(m,rows,positions,mark,limit,turnover):
    base = index(read(PRIOR/"inputs/exits.csv"),"model","case")
    nav = D(base[m,"BEFORE"]["nav_usd"])
    by_issue = {}
    for (model,sid),row in rows.items():
        if model==m:
            p = positions[model,sid]
            by_issue[sid] = (int(p["shares"])+int(row["cash_limited_signed"]))*D(p["mark_usd"])
    equity = sum(by_issue.values())
    top = max(by_issue.values())
    marked = nav-turnover*D("0.0003")
    check(marked==D(mark["full_nav_usd"]),m,"mark NAV")
    for result in (mark,limit):
        value = D(result["full_nav_usd"])
        check(D(result["full80_usd"])==D("0.8")*value-equity and
              D(result["full10_usd"])==D("0.1")*value-top and
              by_issue[result["full10_security_id"]]==top,m,"exposures")
    # Потеря относительно полного пакета на отметках до первого касания 10%
    return marked-10*top


def cents(usd):
    value = D(usd)*100
    check(value==int(value),"precision",usd)
    return int(value)


def depth_bound(m,side,rows,positions,usd):
    # Потеря на второй ступени в десятитысячных долях цента на акцию
    rates = []
    for (model,sid),row in rows.items():
        q = int(row["cash_limited_signed"])
        if model!=m or not q or side!=("BUY" if q>0 else "SELL") and side!="ALL":
            continue
        price = cents(positions[model,sid]["mark_usd"])
        deviation = price*5//100
        rates.append(Fraction(deviation*(10003 if q>0 else 9997),price))
    total = cents(usd)
    check(rates and total>0 and min(rates)>=0,m,side,"nonempty")
    def bound(rate):
        # Верхний предел потерь в тех же единицах равен 10T
        missing = min(total,10*total//rate) if rate else total
        return D(total-missing)/100
    return bound(min(rates)),bound(max(rates))


def packets(out):
    from research.hq_reviews.r39.results.terra_a import run as depth
    decisions = read(PRIOR/"inputs/decision.csv")
    keys = index(decisions,"model","security_id")
    positions = index([r for r in read(HERE.parent/"r38/results/sol_1/output/issues.csv")
                       if r["case"]=="BEFORE"],"model","security_id")
    values = json.loads((PRIOR/"attempt/result.json").read_bytes())["diagnostics"]
    check(len(keys)==59 and keys.keys()==positions.keys() and
          sum(int(r["cash_limited_signed"])!=0 for r in decisions)==41,"decision coverage")
    # Отдельная копия каждой роли, порядок тестового набора не является ключом
    offers = index(limits.evaluate(ROOT,[r.copy() for r in decisions]),"model","price")
    levels = index(depth.evaluate(ROOT,[r.copy() for r in decisions]),"model","side")
    check(len(offers)==6 and len(levels)==9,"summary coverage")
    links = []
    for m in MODELS:
        diag = values[m]
        mark,limit = offers[m,"MARK"],offers[m,"LIMIT"]
        balance = index(diag["rows"],"security_id")
        turnover = {"BUY":D(0),"SELL":D(0)}
        for (model,sid),row in keys.items():
            if model!=m:
                continue
            q = int(row["cash_limited_signed"])
            p = positions[m,sid]
            check(row["signal"]==SIGNAL and q==balance[sid,]["cash_limited_signed"] and
                  int(p["shares"])+q>=0 and (p["active"]=="True" or int(p["shares"])+q==0),m,sid)
            turnover["BUY" if q>0 else "SELL"] += abs(q)*D(p["mark_usd"])
        turnover["ALL"] = turnover["BUY"]+turnover["SELL"]
        for side,usd in turnover.items():
            level = levels[m,side]
            check(D(level["turnover_usd"])==usd and level["actual_depth"]=="UNKNOWN",m,side,"turnover")
            low,high = depth_bound(m,side,keys,positions,usd)
            if level["status"]=="OK":
                check(low<=D(level["minimum_usd"])<=D(level["guarantee_usd"])<=usd,m,side,"threshold")
                if level["max_failure_usd"]!="NO_FAILURE":
                    check(D(level["max_failure_usd"])<high,m,side,"failure")
            else:
                check(level["status"]=="UNKNOWN" and level["reason"]=="RESOURCE_LIMIT" and
                      level["minimum_usd"]==level["guarantee_usd"]=="UNKNOWN",m,side,"depth status")
            level.update(necessary_bound_usd=low,sufficient_bound_usd=high)
        for r in (mark,limit):
            check(D(r["reserve_usd"])==D(diag["reserve_usd"]) and
                  D(r["unused_usd"])==D(diag["unused_usd"])>=0,m,"cash")
            for n in ("80","10"):
                check(D(r["worst"+n+"_usd"])<=D(r["full"+n+"_usd"]),m,n,"partial")
        issue_limit = full_check(m,keys,positions,mark,limit,turnover["ALL"])
        loss = turnover["ALL"]/1000
        floor80 = max(D(limit["full80_usd"]),D(mark["full80_usd"])-D("0.8")*loss)
        floor10 = max(D(limit["full10_usd"]),D(mark["full10_usd"])-D("0.1")*loss)
        links.append(dict(model=m,turnover_usd=turnover["ALL"],loss_cap_usd=loss,
                          exact_guarantee_usd=levels[m,"ALL"]["guarantee_usd"],
                          sufficient_bound_usd=levels[m,"ALL"]["sufficient_bound_usd"],
                          full10_security_id=mark["full10_security_id"],loss_to_10_usd=issue_limit,
                          floor80_usd=floor80,floor10_usd=floor10,
                          guarantee_full_within_cap="YES" if min(floor80,floor10)>=0 else "NOT_PROVEN",
                          actual_execution="UNKNOWN"))
    save(out/"limits.csv",list(offers.values()))
    save(out/"depth.csv",list(levels.values()))
    save(out/"combined.csv",links)


if __name__=="__main__":
    destination = Path(sys.argv[1])
    destination.mkdir()
    forecasts(destination)
    reconcile_rights(destination)
    packets(destination)
