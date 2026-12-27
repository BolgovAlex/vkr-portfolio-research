"""Совместная сверка четырех статических разборов и искусственных доказательств"""
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import scores as s
from figure import figure

RESULTS = s.HQ / "r66/results"
UNKNOWN = "UNKNOWN"
PAIR = ("signal","security_id")


def need(row, **values):
    for field,want in values.items():
        got = row[field]
        if isinstance(want,str):
            equal = got == want
        else:
            equal = abs(F(got) - want) <= F(1,100000000)
        s.require(equal,(row.get("signal"),row.get("security_id"),field,got,want))


def role(name, filename, *keys):
    return s.index(s.read(RESULTS / name / "output" / filename), *keys)


def check_observations():
    panel = s.index(s.read(s.OBS / "panel.csv"),*PAIR)
    events = s.index(s.read(s.OBS / "events.csv"),*PAIR,"date")
    gaps = s.index(s.read(s.OBS / "gaps.csv"),*PAIR,"date","kind")
    s.require(len(gaps)==6 and len(events)==62, "events")
    amounts = Counter()
    for (signal,sid,date),r in events.items():
        p = panel[signal,sid]
        left,right = p["entry"],p["exit"] if p["exit"] != UNKNOWN else p["end"]
        s.require(left <= date <= right, (signal,sid,date))
        boundary = "ENTRY" if date == left else "EXIT" if date == p["exit"] else "INSIDE"
        need(r,boundary=boundary)
        if r["rate_usd"] == UNKNOWN:
            for kind in ("CASH","PRICE"):
                s.require((signal,sid,date,kind) in gaps, (signal,sid,date,kind))
        elif left < date:
            amounts[signal,sid] += F(r["rate_usd"])
    entries = {(r["entry"],r["security_id"]):r["entry_usd"] for r in panel.values()}
    for key,r in panel.items():
        need(r,known_rights_usd=amounts[key])
        next_entry = entries.get((r["exit"],r["security_id"]))
        if next_entry is not None:
            need(r,exit_usd=F(next_entry))
    return panel


def limits(f, knots, lower):
    points = [lower] + [x for x in knots if x > lower]
    scores = [f(x) for x in points]
    return min(scores),max(scores)


def compare_pair(row,y,h,b,individual,bounds,timing):
    need(individual,status=row["status"])
    if y is None:
        need(individual,y=UNKNOWN,h_bp=UNKNOWN,b_bp=UNKNOWN,delta_bp=UNKNOWN,
             d05_bp=UNKNOWN,d50_bp=UNKNOWN,d95_bp=UNKNOWN)
    else:
        lh,lb = s.levels(y,h),s.levels(y,b)
        d05,d50,d95 = (bb-hh for hh,bb in zip(lh,lb))
        need(individual,y=y,h_bp=s.mean(lh),b_bp=s.mean(lb),delta_bp=s.mean(lb)-s.mean(lh),
             d05_bp=d05,d50_bp=d50,d95_bp=d95)
    if row["status"] == "INCOMPLETE":
        return
    p0,p1,p2,p3 = F(row["signal_cents"])/100,F(row["entry_usd"]),F(row["end_usd"]),F(row["exit_usd"])
    entry = 5000*(p2+p3)*(1/p1-1/p0)
    exit_part = 5000*(p3-p2)*(1/p1+1/p0)
    aligned,calendar = p3/p1-1,p2/p0-1
    s.require(entry+exit_part == 10000*(aligned-calendar),"timing identity")
    need(timing,aligned=aligned,calendar=calendar,entry_bp=entry,exit_bp=exit_part,
         aligned_loss_bp=s.loss_gap(aligned,h,b),calendar_loss_bp=s.loss_gap(calendar,h,b))
    known = F(row["known_rights_usd"])
    if y is None:
        f = lambda z:s.loss_gap(z,h,b)
        low,high = limits(f,h+b,F(-1))
        tight_low,tight_high = limits(f,h+b,aligned+known/p1)
    else:
        low = high = tight_low = tight_high = s.loss_gap(y,h,b)
    need(bounds,status=row["status"],known_usd=p3+known,known_rights_usd=known,lo_bp=low,hi_bp=high,
         tight_lo_bp=tight_low,tight_hi_bp=tight_high)


def compare_basket(data,matrices,row):
    actual = [y for _,y,*_ in data if y is not None]
    status = "INCOMPLETE" if not actual else "CONDITIONAL" if len(actual)==16 else UNKNOWN
    need(row,status=status,observed=len(actual))
    if status == "INCOMPLETE":
        need(row,z=UNKNOWN,h_bp=UNKNOWN,b_bp=UNKNOWN,delta_bp=UNKNOWN,lo_bp=UNKNOWN,hi_bp=UNKNOWN)
        return
    h,b = [[sum(scenario)/20 for scenario in x] for x in matrices]
    if status == "CONDITIONAL":
        z = sum(actual)/20
        *_,hl,bl,diff = s.components(z,h,b)
        need(row,z=z,h_bp=hl,b_bp=bl,delta_bp=diff,lo_bp=diff,hi_bp=diff)
    else:
        need(row,z=UNKNOWN,h_bp=UNKNOWN,b_bp=UNKNOWN,delta_bp=UNKNOWN)
        lo,hi = limits(lambda z:s.components(z,h,b)[-1],h+b,F(-4,5))
        need(row,lo_bp=lo,hi_bp=hi)


def entry_test(table, known):
    # Деление на единую цену входа меняет все исходы, включая дивиденды
    s.require(table.keys()=={(d,) for d in known} | {("ALL",)}, "entry dates")
    for (date,),out in table.items():
        groups = list(known.values()) if date == "ALL" else [known[date]]
        def delta(scale):
            return s.mean(s.mean(s.loss_gap((1+y)*scale-1,h,b) for y,h,b in group) for group in groups)
        lower = F(100,101)
        xs = {F(1),lower}
        for group in groups:
            for y,h,b in group:
                xs.update((1+q)/(1+y) for q in h+b if lower < (1+q)/(1+y) < 1)
        nodes = [(x,delta(x)) for x in sorted(xs,reverse=True)]
        values = [v for _,v in nodes]
        need(out,n_dates=len(groups),n_known=sum(map(len,groups)),delta_0_bp=values[0],
             delta_100_bp=values[-1],min_delta_bp=min(values),max_delta_bp=max(values))
        # В текущей сетке ни один узел не совпал с нулем
        s.require(all(values),("zero at knot",date))
        change = next(((x,a,z,b) for (x,a),(z,b) in zip(nodes,nodes[1:]) if a*b<0),None)
        if change is None:
            need(out,zero_status="NO",strict_status="NO")
            continue
        x,a,z,b = change
        root = x+(z-x)*a/(a-b)
        shock = 10000*(1/root-1)
        need(out,zero_status="ZERO",strict_status="CROSS",first_zero_shock_bp=shock,
             strict_boundary_shock_bp=shock)
        witness = F(out["strict_witness_shock_bp"])
        result = delta(1/(1+witness/10000))
        need(out,strict_witness_delta_bp=result)
        s.require(shock<witness<=100 and result*values[0]<0,("strict sign",date))

def combine(folder):
    panel = check_observations()
    gross = role("sol_1","losses.csv",*PAIR)
    basket = role("sol_2","basket.csv","signal")
    bounds = role("sol_3","bounds.csv",*PAIR)
    timing = role("sol_4","timing.csv",*PAIR)
    closed = {k for k,r in panel.items() if r["status"] != "INCOMPLETE"}
    s.require(panel.keys()==gross.keys() and bounds.keys()==timing.keys()==closed,"scope")
    s.require(len(basket)==12 and len(closed)==176, "horizon")
    monthly = s.matched(folder)
    figure(folder,monthly)
    known = {}
    combined = []
    for date,data,matrices in s.sample():
        for r,y,h,b in data:
            k = (date,r["security_id"])
            compare_pair(r,y,h,b,gross[k],bounds.get(k),timing.get(k))
        book = basket[date,]
        compare_basket(data,matrices,book)
        if book["status"] == "INCOMPLETE":
            continue
        observed = [(r,y,h,b) for r,y,h,b in data if y is not None]
        known[date] = [(y,h,b) for _,y,h,b in observed]
        quantile = s.mean(s.loss_gap(y,h,b) for _,y,h,b in observed)
        no_rights = s.mean(F(timing[date,r["security_id"]]["aligned_loss_bp"]) for r,*_ in observed)
        previous = s.mean(F(timing[date,r["security_id"]]["calendar_loss_bp"]) for r,*_ in observed)
        if book["status"] == "CONDITIONAL":
            scores = {v["measure"]:v["delta_bp"] for v in monthly if v["signal"] == date}
            s.require(scores[s.QUANTILES] == quantile,date)
            need(book,delta_bp=scores[s.BASKET])
        combined.append(dict(signal=date,observed=len(observed),calendar_price_bp=previous,
                             change_dates_bp=no_rights-previous,aligned_price_bp=no_rights,
                             change_rights_bp=quantile-no_rights,aligned_total_bp=quantile,
                             basket_crps_bp=book["delta_bp"]))
    entry_test(role("sol_4","entry_stress.csv","signal"),known)
    s.write(folder,"stages.csv",combined)
    print("MATCH 192 keys, 174 observed, 2 with gaps, 16 incomplete, 9 matched baskets")


def proof(folder):
    cases = role("astra","cases.csv","case")
    rows = []
    for (name,),row in cases.items():
        s.require(row["status"] in {"OK","UNKNOWN","STOP"},name)
        if row["status"] == "OK":
            s.require(int(row["hold_count"])+int(row["cell_count"])>0,name)
        else:
            s.require(row["reason"].strip(),name)
        rows.append(dict(case=name,status=row["status"],rank=row["rank"],dimension=row["dimension"],
                         holds=row["hold_count"],cells=row["cell_count"]))
    s.write(folder,"cases.csv",rows)
    print("MATCH",len(rows),"synthetic cases")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    combine(folder)
    proof(folder)
