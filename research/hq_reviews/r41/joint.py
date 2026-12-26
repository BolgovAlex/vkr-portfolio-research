"""Проверка результатов R40 на общих входах до подачи"""
from decimal import Decimal as D, localcontext
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import math
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r40.joint import MODELS, SIGNAL, check, index, read, save
from research.hq_reviews.r40.results.sol_2.run import preflight

HQ = HERE.parent
PRIOR = HQ/"r40"
ROLES = PRIOR/"results"
LIMITS = index(read(PRIOR/"inputs/limits.csv"),"model","price")
BOUNDARY = index(read(ROLES/"sol_2/output/boundary.csv"),"model")


def forecasts(out):
    base = ROLES/"astra/output"
    portfolios = index(read(base/"books.csv"),"portfolio")
    for m in MODELS:
        book,mark = portfolios[m,],LIMITS[m,"MARK"]
        check(D(book["nav_after_usd"])==D(mark["full_nav_usd"]) and
              D(book["equity_usd"])==D(mark["full_equity_usd"]) and
              D(book["nav_before_usd"])-D(book["nav_after_usd"])==
              D(book["commission_usd"])==(D(book["buys_usd"])+D(book["sells_usd"]))*D("0.0003"),m,"NAV")
    scenarios = index(read(base/"scenarios.csv"),"interpolation","forecast","portfolio","scenario")
    means = index(read(base/"cross.csv"),"interpolation","forecast","portfolio")
    parts = index(read(base/"decomposition.csv"),"interpolation","order")
    check(len(scenarios)==720 and len(means)==12 and len(parts)==6,"comparison size")
    result = []
    with localcontext() as ctx:
        ctx.prec = 60
        half = D("0.5e-36")
        for rule in ("separate","once"):
            mu = {}
            for forecast in "HB":
                for m in MODELS:
                    x = [D(scenarios[rule,forecast,m,str(i)]["multiplier"]) for i in range(1,61)]
                    r = means[rule,forecast,m]
                    check(min(x)>0 and sum(v<1 for v in x)==int(r["below_one"]),rule,forecast,m)
                    rate = sum(v.ln() for v in x)*10000/60
                    # В CSV и множители, и средние округлены до 36 знаков после запятой
                    error = 10000*half/(min(x)-half)+half
                    check(abs(rate-D(r["expected_log_bp"]))<=error,rule,forecast,m,"log growth")
                    mu[forecast,m] = D(r["expected_log_bp"])
                h,b,market = (mu[forecast,m] for m in MODELS)
                result.append(dict(interpolation=rule,forecast=forecast,b_minus_h_bp=b-h,
                                   b_minus_m_bp=b-market,h_minus_m_bp=h-market,realized="UNKNOWN"))
            first = mu["B","H"]-mu["H","H"]
            last = mu["B","B"]-mu["H","B"]
            total = mu["B","B"]-mu["H","H"]
            for order,change in (("forecast_first",first),("portfolio_first",last),("average",(first+last)/2)):
                row = parts[rule,order]
                # Две округленные оценки и независимо округленная разность
                for field,value in (("forecast_bp",change),("portfolio_bp",total-change),("total_bp",total)):
                    check(abs(value-D(row[field]))<=3*half,rule,order,field)
                check(D(row["residual_bp"])==0 and row["check"]=="PASS",rule,order,"exact calculation")
    save(out/"forecasts.csv",result)


def packages(out):
    changes = index(read(HQ/"r39/inputs/decision.csv"),"model","security_id")
    positions = index([r for r in read(HQ/"r38/results/sol_1/output/issues.csv") if r["case"]=="BEFORE"],
                      "model","security_id")
    check(changes.keys()==positions.keys() and len(changes)==59,"source positions")
    front = index(read(ROLES/"sol_1/output/frontiers.csv"),"model","price","regime")
    check(len(front)==12 and len(BOUNDARY)==3,"frontier coverage")
    summary = []
    for m in MODELS:
        totals = BOUNDARY[m,]
        buys = []
        nonzero = 0
        for key,row in changes.items():
            if key[0]!=m:
                continue
            q = int(row["cash_limited_signed"])
            check(row["signal"]==SIGNAL and int(positions[key]["shares"])+q>=0,key)
            nonzero += q!=0
            if q>0:
                limit_cents = math.floor(D(positions[key]["mark_usd"])*105)
                buys.append((q,D(limit_cents)*D("0.010003")))
        base = sum(q*unit for q,unit in buys)
        check(nonzero==int(totals["nonzero"]) and base==D(totals["reserve_usd"]) and
              base+D(totals["unused_usd"])==D(totals["cash_before_usd"]),m,"initial reserve")
        for price in ("MARK","LIMIT"):
            reserves = {}
            for regime in ("INDEPENDENT","SOLD"):
                line = front[m,price,regime]
                check(line["status"]=="PASS" and line["included"] in ("True","False"),m,price,regime)
                right = Fraction(line["right"])
                included = line["included"]=="True"
                check(0<right<=1 and (right==1 or not included),m,price,"boundary")
                def retain(q):
                    return math.floor(q*right) if included else math.ceil(q*right)-1
                reserve = sum(retain(q)*unit for q,unit in buys)
                removed = sum(q-retain(q) for q,_ in buys)
                check(removed==int(line["removed_shares"]) and base-reserve==D(line["released_usd"]),
                      m,price,regime,"last interval")
                reserves[regime] = (reserve,removed)
            first,second = reserves["INDEPENDENT"],reserves["SOLD"]
            check(first[0]<=second[0]<=base and 0<=second[1]<=first[1],m,price,"sale confirmation")
            summary.append(dict(model=m,price=price,base_reserve_usd=base,independent_usd=first[0],
                                sold_usd=second[0],restored_usd=second[0]-first[0],
                                restored_shares=first[1]-second[1],still_removed=second[1],submission="STOP"))
    save(out/"reserves.csv",summary)


def cash(out):
    notices = read(ROLES/"terra_b/output/notices.csv")
    events = index(notices,"model")
    expected = index(read(ROLES/"sol_2/output/readiness.csv"),"model","mode")
    check(len(events)==3 and len(expected)==9,"FE coverage")
    result = []
    for mode in ("STRICT","KEEP","PLAN_CLOSE"):
        observed = index(preflight(ROOT,[r.copy() for r in notices],mode),"model")
        check(len(observed)==3,"FE validation")
        for m in MODELS:
            notice,report = events[m,],observed[m,]
            for part in ("account","queue"):
                current = (HQ/"r34/inputs"/f"{m}.{part}.json").read_bytes()
                check(sha256(current).hexdigest()==notice[part+"_sha256"]==BOUNDARY[m,][part+"_sha256"],
                      m,part,"snapshot")
            check({name:str(value) for name,value in report.items()}==expected[m,mode],m,mode,"receipt")
            check(notice["actual_credit"]==notice["actual_available"]=="UNKNOWN" and
                  report["submission"]=="STOP" and
                  D(report["reserve_usd"])==D(BOUNDARY[m,]["reserve_usd"]),m,mode,"availability")
            if mode=="STRICT":
                check(report["status"]=="STOP" and report["delta_today_usd"]==
                      report["delta_next_usd"]=="UNKNOWN",m,"strict")
            else:
                change = D(notice["claim_usd"]) if mode=="PLAN_CLOSE" else D(0)
                check(report["status"]=="CONDITIONAL" and D(report["delta_today_usd"])==0 and
                      D(report["delta_next_usd"])==change,m,"conditional")
            result.append(report)
    save(out/"cash.csv",result)


def thresholds(out):
    old = index(read(PRIOR/"inputs/depth.csv"),"model","side")
    new = index(read(ROLES/"terra_a/output/thresholds.csv"),"model","side")
    check(len(new)==9 and new.keys()==old.keys(),"depth coverage")
    fields = ("minimum_usd","max_failure_usd","guarantee_usd")
    results = []
    for key,prior in old.items():
        current = new[key]
        check(current["actual_depth"]=="UNKNOWN",key,"observability")
        low,high = (D(prior[name]) for name in ("necessary_bound_usd","sufficient_bound_usd"))
        if prior["status"]=="OK":
            check(all(D(current[f])==D(prior[f]) for f in fields),key,"unchanged side")
        if current["status"] in ("PASS","OK"):
            minimum,failure,guarantee = (D(current[f]) for f in fields)
            check(low<=minimum<=guarantee<=D(prior["turnover_usd"]) and
                  0<=failure<high and failure<guarantee,key,"threshold bounds")
        else:
            check(prior["status"]=="UNKNOWN" and current["status"]=="UNKNOWN",key,"unknown status")
        results.append(dict(model=key[0],side=key[1],status=current["status"],necessary_usd=low,
                            sufficient_usd=high,**{f:current[f] for f in fields},actual_depth="UNKNOWN"))
    save(out/"depth.csv",results)


if __name__=="__main__":
    destination = Path(sys.argv[1])
    destination.mkdir()
    forecasts(destination)
    packages(destination)
    cash(destination)
    thresholds(destination)
