"""Совместное сравнение стратегий на завершенном периоде разработки США"""
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"r68"
ROLES = BASE/"results"
SHARED = BASE/"shared"
ANNUAL = BASE.parent/"r67/year3/record/record"
MODELS = "HBM"
PAIRS = ("BM", "BH", "HM")


def need(test, key):
    if not test:
        raise ValueError(key)


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write(rows, path):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def decimal(value):
    return D(value.numerator)/value.denominator if isinstance(value, Q) else D(value)


def fmt(value):
    return format(decimal(value),".12f")


def collect():
    original = json.loads((ANNUAL/"measures.json").read_bytes())
    account_rows = read(SHARED/"accounts.csv")
    dates = sorted({r["date"] for r in account_rows})
    need(len(dates)==253 and (dates[0],dates[-1])==("2019-12-31","2020-12-30"),"dates")
    need(original["status"]=="OK" and original["last_common"]==dates[-1],"archive")
    month_end = [t for t,next_t in zip(dates, dates[1:]+[""]) if next_t[:7]!=t[:7]]
    executions = sorted({r["execution"] for r in read(SHARED/"batches.csv")})
    need(len(executions)==12 and len(month_end)==13 and all(
        a<t<b for a,t,b in zip(month_end,executions,month_end[1:])),"calendar")
    accounts = {}
    need(len(account_rows)==759,"length")
    for model in MODELS:
        ref = original["accounts"][model]
        data = [v for v in account_rows if v["model"]==model]
        need([v["date"] for v in data]==dates==[v["date"] for v in ref["daily"]],model)
        nav = {r["date"]:int(r["nav_micro"]) for r in data}
        need(nav[dates[0]]==100000000000 and min(nav.values())>0,model)
        turnover = Q()
        for row, check in zip(data,ref["daily"]):
            t = row["date"]
            need(nav[t]==check["nav_micro"] and nav[t]==sum(int(row[f+"_micro"])
                 for f in ("cash","pending","rights","stock")),(model,t,"account"))
            if t==dates[0]:
                continue
            cost = int(row["cost_micro"])
            gross = check["buy_micro"]+check["sell_micro"]
            need(gross==int(row["turnover_micro"]) and cost*10000==gross*3,(model,t,"fees"))
            need(t in executions or not gross,(model,t,"batch"))
            turnover += Q(gross,nav[t]+cost)
        need(ref["price_micro"]+ref["earned_micro"]-ref["commission_micro"]==
             nav[dates[-1]]-nav[dates[0]]==ref["change_micro"],model)
        accounts[model] = dict(nav=nav,turnover=turnover,drawdown=Q(ref["drawdown"]),
                               price=ref["price_micro"],rights=ref["earned_micro"],
                               fees=ref["commission_micro"],traded=ref["gross_turnover_micro"])
    return accounts, month_end, executions


def split(accounts, dates, executions):
    # Оба календаря начинаются и заканчиваются на одних и тех же оценках счета
    pieces, contrasts = [], {}
    for pair in PAIRS:
        a,b = (accounts[m] for m in pair)
        def growth(t0,t1):
            ratio = Q(a["nav"][t1]*b["nav"][t0],a["nav"][t0]*b["nav"][t1])
            return decimal(ratio).ln()*10000
        full = growth(dates[0],dates[-1])
        mid = growth(executions[0],executions[-1])
        edge = full-mid
        for calendar, grid in (("execution",[dates[0],*executions,dates[-1]]),("calendar",dates)):
            values = []
            for n,(s,t) in enumerate(zip(grid,grid[1:])):
                phase = "period"
                if calendar=="execution" and n in (0,12):
                    phase = "initial" if not n else "final"
                effect = growth(s,t)
                values.append(effect)
                pieces.append(dict(pair=pair,calendar=calendar,phase=phase,start=s,end=t,log_bp=fmt(effect)))
            need(abs(sum(values)-full)<D("1e-40"),(pair,calendar,"growth"))
            if calendar=="execution":
                need(abs(values[0]+values[-1]-edge)<D("1e-40"),(pair,"edges"))
        diff = {k:a[k]-b[k] for k in ("price","rights","fees","traded","turnover","drawdown")}
        diff["capital"] = a["nav"][dates[-1]]-b["nav"][dates[-1]]
        need(diff["capital"]==diff["price"]+diff["rights"]-diff["fees"],pair)
        diff.update(full=full,edge=edge,mid=mid)
        contrasts[pair] = diff
    for field in contrasts["BM"]:
        gap = contrasts["BM"][field]-contrasts["BH"][field]-contrasts["HM"][field]
        need(abs(gap)<D("1e-40"),("contrast",field))
    return pieces,contrasts


def role(who,file):
    return read(ROLES/who/"output"/(file+".csv"))


def one(rows,**filters):
    chosen = [r for r in rows if all(r[k]==v for k,v in filters.items())]
    need(len(chosen)==1,filters)
    return chosen[0]


def check_dates(pieces):
    by_key = {}
    for r in role("astra","periods")+role("astra","edges"):
        cal = r.get("calendar","execution_11").split("_")[0]
        key = (r["pair"].replace("-",""),cal,r["start"],r["end"])
        need(key not in by_key,key)
        by_key[key] = r["gap_bp"]
    need(len(pieces)==len(by_key)==75,"period count")
    for item in pieces:
        key = tuple(item[k] for k in ("pair","calendar","start","end"))
        need(abs(D(item["log_bp"])-D(by_key[key]))<=D("0.000000000000501"),key)


def coverage(accounts):
    margins = role("sol_2","capacity")
    events = role("sol_3","books")
    batches = read(SHARED/"batches.csv")
    charges = role("sol_2","fees")
    need(len(batches)==len(margins)==36,"batches")
    for model in MODELS:
        m = accounts[model]
        book = one(role("sol_1","books"),model=model)
        need(Q(book["turnover_s01"])==m["turnover"] and Q(book["max_drawdown"])==m["drawdown"],model)
        rights = one(events,model=model)
        need(int(rights["accrued_micro"])==int(rights["paid_micro"])+int(rights["open_micro"])==m["rights"],model)
        need(rights["actual_spendability"]=="UNKNOWN",model)
        for rate in (0,3,5,10,25,50):
            item = one(charges,model=model,rate_bp=str(rate))
            need(Q(item["total_fee_micro"])==Q(m["traded"]*rate,10000),(model,rate))
    bounds = []
    for row in margins:
        model,signal = row["model"],row["signal"]
        packet = one(batches,model=model,signal=signal)
        base = Q(row["recorded_cash_micro"])-int(packet["reserve_micro"])
        slope = Q(row["signal_cash_per_bp_micro"])-Q(row["limit_reserve_per_bp_micro"])
        need(slope<0 and base>=0 and base==Q(row["margin_at_3bp_micro"]),(model,signal))
        limit = Q(3)-base/slope
        need(limit==Q(row["signal_limit_bp_exact"]) and base+7*slope==Q(row["margin_at_10bp_micro"]),signal)
        bounds.append((limit,model,signal,base,base+7*slope))
    orders = read(SHARED/"orders.csv")
    prices = role("sol_4","orders")
    need(len(orders)==len(prices)==431,"orders")
    headroom = []
    for order in orders:
        r = one(prices,**{k:order[k] for k in ("model","signal","security_id")})
        need(all(r[k]==v for k,v in order.items()),order)
        if int(order["filled"]):
            q = Q(int(order["limit_cents"]),int(order["close_cents"]))-1
            q = q*10000 if int(order["filled"])>0 else -q*10000
            need(q>=0 and Q(r["headroom_bp"])==q,order)
            headroom.append(q)
    need(len(headroom)==409,"fills")
    return min(bounds),min(headroom)


def table(summary, cash, price):
    intervals = role("astra","intervals")
    orders = role("sol_4","frontiers")
    limit,model,signal,margin3,margin10 = cash
    result = []
    for pair,d in summary.items():
        name = "-".join(pair)
        t = one(role("sol_1","limits"),pair=name)
        f = one(role("sol_2","pairs"),pair=name,rate_bp="10")
        r = one(role("sol_3","pairs"),pair=name)
        s = one(orders,pair=name)
        need(Q(t["turnover_gap_pp"])==100*d["turnover"] and Q(t["drawdown_gap_pp"])==100*d["drawdown"],name)
        need((t["turnover_status"]=="PASS")==(d["turnover"]<=Q(1,4)) and
             (t["drawdown_status"]=="PASS")==(d["drawdown"]<=Q(1,20)),name)
        need(Q(f["price_gap_micro"])==d["price"] and
             Q(r["accrued_gap_micro"])==Q(f["rights_gap_micro"])==d["rights"],name)
        need(Q(f["fixed_total_gap_micro"])==d["capital"]-Q(7*d["traded"],10000) and
             Q(f["common_limit_bp_exact"])==limit and f["adaptive_path_status"]=="UNKNOWN",name)
        need(Q(s["initial_gap_micro"])==d["capital"] and Q(s["uniform_limit_bp"])==price,name)
        for cal,n,total in (("execution_11",11,d["mid"]),("calendar_12",12,d["full"])):
            i = one(intervals,pair=name,calendar=cal,block="6")
            mean = total/n
            threshold = D("1.005").ln()*10000/12
            need(abs(D(i["threshold_bp"])-threshold)<D("1e-14") and
                 abs(D(i["estimate_bp"])-mean)<D("1e-14"),(name,cal))
            lo,hi = D(i["sim_lo_bp"]),D(i["sim_hi_bp"])
            need(i["status"]=="OK" and int(i["vectors"])==n**2 and int(i["draws"])==10000,(name,cal))
            growth = ("POSITIVE" if mean>=threshold and lo>0 else
                      "NEGATIVE" if mean<=-threshold and hi<0 else
                      "EQUIVALENT" if -threshold<lo<=hi<threshold else "UNRESOLVED")
            need(growth==i["growth_only"],(name,cal,growth))
            result.append(dict(
                pair=name,calendar=cal,n=n,log_total_bp=fmt(total),mean_bp=fmt(mean),
                threshold_bp=fmt(threshold),low_bp=fmt(lo),high_bp=fmt(hi),growth=growth,
                turnover_gap_pp=fmt(100*d["turnover"]),turnover=t["turnover_status"],
                drawdown_gap_pp=fmt(100*d["drawdown"]),drawdown=t["drawdown_status"],
                capital_gap_micro=d["capital"],price_gap_micro=d["price"],rights_gap_micro=d["rights"],
                fee_gap_micro=d["fees"],paid_gap_micro=r["paid_gap_micro"],
                rights_min_micro=r["independent_lo_micro"],rights_max_micro=r["independent_hi_micro"],
                fixed_gap_at_10bp_micro=f["fixed_total_gap_micro"],pair_reserve_at_10bp=f["pair_reserve_status"],
                price_only_equal_bp=fmt(Q(s["touch_bp"])),year_risk="UNKNOWN",adaptive_10bp="UNKNOWN"))
    note = dict(commission_max_bp=str(limit),binding=model,signal=signal,
                margin_3bp_micro=str(margin3),margin_10bp_micro=str(margin10),
                adverse_price_max_bp=str(price),scope="FIXED_TRANSACTIONS",
                price_and_cash_joint="UNKNOWN",decision="NO_FREEZE",independent_window="NOT_TESTED")
    return result,note


def analyze(destination):
    with localcontext() as ctx:
        ctx.prec = 55
        accounts, dates, executions = collect()
        pieces, summary = split(accounts,dates,executions)
        check_dates(pieces)
        rows,note = table(summary,*coverage(accounts))
    destination.mkdir()
    write(pieces,destination/"periods.csv")
    write(rows,destination/"comparison.csv")
    (destination/"limits.json").write_text(json.dumps(note,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    print("MATCH 75 periods, 36 batches, 431 orders, 18 tariff totals, 6 comparisons")


if __name__=="__main__":
    analyze(Path(sys.argv[1]))
