"""Сверка общей глубины и полных очередей R42 на входах разработки"""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r40.joint import MODELS, check, index, read, save

R42 = HQ/"r42"
ROLES = R42/"results"
PAIRS = ("B-H", "B-M", "H-M")
KEY = ("security_id", "trade_side", "depth_shares")


def portfolio(out, grid):
    old = index(read(HQ/"r40/inputs/limits.csv"),"model","price")
    cap = index(read(HQ/"r40/inputs/combined.csv"),"model")
    risks = index(read(ROLES/"sol_1/output/risk.csv"),"model",*KEY)
    check(len(grid)==1681 and len(risks)==3*len(grid), "coverage")
    feasible, totals = {}, []
    for m in MODELS:
        base = old[m,"MARK"]
        margins = []
        for k,r in grid.items():
            row = risks[(m,*k)]
            x = D(r[m+"_loss_usd"])
            s = D(base["full80_usd"]) - D("0.8")*x
            t = D(base["full10_usd"]) - D("0.1")*x
            check(D(row["nav_usd"])+x == D(base["full_nav_usd"]) and
                  D(row["slack80_usd"])==s and D(row["slack10_usd"])==t and
                  row["tightest"]==base["full10_security_id"] and
                  row["passes"]==("YES" if min(s,t)>=0 else "NO"), m,k,"limits")
            margins.append((s,t))
        totals.append(dict(model=m,keys=len(margins),pass_count=sum(min(s,t)>=0 for s,t in margins),
                           worst80_usd=min(x[0] for x in margins),worst10_usd=min(x[1] for x in margins),
                           tightest=base["full10_security_id"],submission="STOP"))
    for pair in PAIRS:
        a,b = pair.split("-")
        for k, row in grid.items():
            x,y = D(row[a+"_loss_usd"]),D(row[b+"_loss_usd"])
            both = x<=D(cap[a,]["loss_cap_usd"]) and y<=D(cap[b,]["loss_cap_usd"])
            feasible[(pair,*k)] = (both, both and all(risks[(m,*k)]["passes"]=="YES" for m in (a,b)))
    save(out/"risk.csv",totals)
    return feasible


def costs(grid, feasible):
    pairs = index(read(ROLES/"sol_4/output/costs.csv"),"pair",*KEY)
    check(feasible.keys()==pairs.keys(), "cost keys")
    for (pair,*fields),z in pairs.items():
        a,b = pair.split("-")
        row = grid[tuple(fields)]
        x,y = D(row[a+"_loss_usd"]),D(row[b+"_loss_usd"])
        within = feasible[(pair,*fields)][0]
        check(x==D(z["left_loss_usd"]) and y==D(z["right_loss_usd"]) and
              x-y==D(z["delta_usd"]) and z["both_within_cap"]==("YES" if within else "NO"),pair,fields)


def comparisons(out, grid, feasible):
    previous = index(read(R42/"inputs/signs.csv"),"interpolation","forecast","pair")
    check(len(previous)==12, "one-sided comparisons")
    ends = {}
    for (issue,side,d),row in grid.items():
        maximum = max(int(row[m+"_shares"]) for m in MODELS)
        ends[issue,side] = maximum
        if int(d)==maximum:
            check(all(D(row[m+"_loss_usd"])==0 for m in MODELS),issue,"full depth")
    check(len(ends)==19,"issues")
    runs = defaultdict(list)
    for row in read(ROLES/"astra/output/sign_runs.csv"):
        key = tuple(row[k] for k in ("interpolation","forecast","pair","security_id","trade_side"))
        runs[key].append((int(row["first_depth"]), int(row["last_depth"]), row["sign"]))
    check(len(runs)==len(previous)*len(ends),"per issue")
    results,summary = [],[]
    count = 0
    counts = index(read(ROLES/"astra/output/summary.csv"),"interpolation","forecast","pair")
    check(counts.keys()==previous.keys(), "forecast keys")
    for key,prior in sorted(previous.items()):
        method,forecast,pair = key
        a,b = pair.split("-")
        cases = []
        for (issue,side),last in sorted(ends.items()):
            depths = []
            for lo,hi,sign in sorted(runs[(*key,issue,side)]):
                check(len(depths)==lo and lo<=hi<=last and sign in ("NEG","POS","ZERO","UNKNOWN") and
                      (not depths or depths[-1]!=sign), key, issue, "runs")
                depths.extend([sign]*(hi-lo+1))
            check(len(depths)==last+1 and depths[-1]=="POS",key,issue,"end")
            count += len(depths)
            filtered,negative,eligible = [],[],[]
            for d,sign in enumerate(depths):
                k = issue,side,str(d)
                x,y = D(grid[k][a+"_loss_usd"]), D(grid[k][b+"_loss_usd"])
                if x < D(prior["lower_usd"]):
                    check(sign=="POS",key,k,"right loss cannot hurt left")
                if not y and x > D(prior["upper_usd"]):
                    check(sign=="NEG",key,k,"zero right loss")
                if sign=="NEG":
                    negative.append(d)
                if feasible[(pair,*k)][1]:
                    filtered.append(sign)
                    if sign=="NEG":
                        eligible.append(d)
            check(filtered, key, issue, "no feasible depth")
            first = grid[issue,side,"0"]
            rec = dict(interpolation=method,forecast=forecast,pair=pair,security_id=issue,trade_side=side,
                       left_shares=first[a+"_shares"],right_shares=first[b+"_shares"],
                       max_depth=last,admissible_depths=len(filtered),negative_depths=len(negative),
                       admissible_negative_depths=len(eligible),unknown_depths=depths.count("UNKNOWN"),
                       admissible_unknown_depths=filtered.count("UNKNOWN"),
                       first_negative=negative[0] if negative else "",first_admissible_negative=eligible[0] if eligible else "")
            results.append(rec)
            cases.append(rec)
        left = [r for r in cases if int(r["left_shares"])>0]
        check(len(left)==int(prior["lines"]),key,"left coverage")
        total = sum(r["negative_depths"]>0 for r in cases)
        limited = sum(r["admissible_negative_depths"]>0 for r in cases)
        check(total==int(counts[key]["persists"]) and
              total + int(counts[key]["disappears"])==int(prior["reversed"]),key,"prior reversal")
        check(limited<=total<=int(prior["reversed"]) and limited<=int(prior["reversed_with_cap"]),
              key,"one-sided upper bound")
        summary.append(dict(interpolation=method,forecast=forecast,pair=pair,issues=len(cases),left_active=len(left),
                            prior_negative=prior["reversed"],negative=total,prior_negative_with_cap=prior["reversed_with_cap"],
                            admissible_negative=limited,unknown=sum(r["unknown_depths"]>0 for r in cases),
                            admissible_unknown=sum(r["admissible_unknown_depths"]>0 for r in cases),realized="UNKNOWN"))
    check(count==20172, "all signs")
    save(out/"cases.csv",results)
    save(out/"signs.csv",summary)


def rights(rows):
    source = index(read(HQ/"r34/results/terra_b/output/prior.csv"),"model","security_id","origin")
    bound = index(read(HQ/"r40/results/sol_2/output/boundary.csv"),"model")
    actions = index(read(HQ/"r41/results/sol_3/output/actions.csv"),"model","mode")
    current = index(rows,"model","mode","security_id","origin")
    check(len(current)==54 and len(source)==18 and len(actions)==9,"rights coverage")
    for (m,issue,origin),prior in source.items():
        for mode in ("STRICT","KEEP","PLAN_CLOSE"):
            row = current[m,mode,issue,origin]
            check(D(row["amount_usd"])==D(prior["amount_usd"]) and row["planned_date"]==prior["planned_date"] and
                  all(row[k]==bound[m,][k] for k in ("account_sha256","queue_sha256")),m,mode,issue,"old claim")
            fields = ("credit_close_usd","available_today_usd","available_next_usd")
            if prior["symbol"]=="FE":
                act = actions[m,mode]
                check(issue==act["security_id"] and origin==act["origin"] and
                      row["action"]=={"STRICT":"STOP","KEEP":"PRESERVE","PLAN_CLOSE":"CLOSE"}[mode] and
                      all(row[k]==act[k] or D(row[k])==D(act[k]) for k in fields),m,mode,"FE")
            else:
                check(row["action"]=="PRESERVE" and all(D(row[k])==0 for k in fields),m,mode,issue,"preserve")
    return current

def tickets(out):
    """Связать решение с количеством и оценкой до сделок для отдельной проверки R43"""
    signal = "2020-02-28"
    positions = index([p for p in read(HQ/"r38/results/sol_1/output/issues.csv")
                       if p["case"]=="BEFORE"],"model","signal","security_id")
    orders = index(read(HQ/"r39/inputs/decision.csv"),"model","signal","security_id")
    boundary = index(read(HQ/"r40/results/sol_2/output/boundary.csv"),"model")
    targets = {}
    for model in MODELS:
        path = HQ/f"r39/attempt/verified/{model}.csv"
        check(sha256(path.read_bytes()).hexdigest()==boundary[model,]["targets_sha256"],model,"target digest")
        rows = read(path)
        check(all(t["model"]==model for t in rows),model)
        targets.update(index(rows,"model","signal","security_id"))
    check(positions.keys()==orders.keys()==targets.keys() and len(orders)==59,"order keys")
    data = []
    for key,p in sorted(positions.items()):
        m,date,sid = key
        a = boundary[m,]
        t = targets[key]
        q = int(orders[key]["cash_limited_signed"])
        held,goal = int(p["shares"]),int(t["target_shares"])
        check(date==signal==a["signal"] and held>=0 and goal>=0 and D(p["mark_usd"])>0 and
              (q==goal-held if goal<=held else 0<=q<=goal-held) and
              (p["active"]=="True" or goal==0) and a["submission"]=="STOP",key)
        data.append(dict(model=m,signal=signal,security_id=sid,active=p["active"],held=held,
                         mark_usd=p["mark_usd"],rule_status=t["rule_status"],target=goal,
                         change=q,account_sha256=a["account_sha256"],queue_sha256=a["queue_sha256"],
                         targets_sha256=a["targets_sha256"],submission="STOP"))
    check(sum(r["change"]!=0 for r in data)==41,"order count")
    save(out/"tickets.csv",data)


def cash(out):
    from research.hq_reviews.r42.results.sol_2.run import apply_queue
    rows = read(ROLES/"sol_3/output/queue.csv")
    original = [row.copy() for row in rows]
    current = rights(rows)
    old = index(read(HQ/"r41/results/sol_2/output/ledger.csv"),"model","mode")
    balances = index(read(ROLES/"sol_2/output/balances.csv"),"model","mode")
    result = index(apply_queue(ROOT,rows),"model","mode")
    check(rows==original and result==balances and result.keys()==old.keys(),"queue to ledger")
    zero = current["B","PLAN_CLOSE","CUSIP.337932107","2020-02-06"]
    check(D(zero["amount_usd"])==0,"FE B")
    for probe in ([row for row in rows if row!=zero],rows+[zero],
                  rows[:-1]+[dict(rows[-1],amount_usd="999999")]):
        before = [row.copy() for row in probe]
        try:
            apply_queue(ROOT,probe)
        except ValueError:
            check(probe==before and rows==original,"partial write")
        else:
            raise ValueError("invalid batch accepted")
    check(index(apply_queue(ROOT,rows),"model","mode")==balances and rows==original,"repeat")
    data = []
    for (m,mode),r in sorted(result.items()):
        prior = old[m,mode]
        claims = [item for k,item in current.items() if k[:2]==(m,mode)]
        total = sum(D(item["amount_usd"]) for item in claims)
        keep = [item for item in claims if item["action"]=="PRESERVE"]
        strict = mode=="STRICT"
        check(len(claims)==int(r["rights_before_count"])==6 and total==D(r["rights_before_usd"]),
              m,mode,"claim totals")
        check(all(prior[k]==value for k,value in r.items() if k in prior),m,mode,"R41")
        check(r["actual_credit"]==r["actual_available"]=="UNKNOWN" and r["submission"]=="STOP",
              m,mode,"authorization")
        if strict:
            check(r["status"]=="STOP" and all(r[k]=="UNKNOWN" for k in (
                "rights_after_count","rights_after_usd","cash_after_close_usd","nav_delta_usd",
                "available_after_reserve_today_usd","available_after_reserve_next_usd")),m,"strict")
        else:
            amount = sum(D(item["amount_usd"]) for item in keep)
            check(len(keep)==int(r["rights_after_count"])==(5 if mode=="PLAN_CLOSE" else 6)
                  and D(r["rights_after_usd"])==amount and D(r["nav_delta_usd"])==0 and
                  D(r["cash_before_usd"])+total==D(r["cash_after_close_usd"])+amount and
                  D(r["available_after_reserve_today_usd"])==D(r["unused_usd"]) and
                  D(r["available_after_reserve_next_usd"])==D(r["unused_usd"])+total-amount,m,mode)
        data.append(dict(model=m,mode=mode,status=r["status"],zero_before=sum(
            D(item["amount_usd"])==0 for item in claims),open_before=len(claims),value_before_usd=total,
            open_after=r["rights_after_count"],value_after_usd=r["rights_after_usd"],
            today_usd=r["available_after_reserve_today_usd"],next_usd=r["available_after_reserve_next_usd"],
            nav_delta_usd=r["nav_delta_usd"],actual_available=r["actual_available"],submission=r["submission"]))
    save(out/"cash.csv",data)


if __name__=="__main__":
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir()
    grid = index(read(R42/"inputs/common.csv"),*KEY)
    feasible = portfolio(folder,grid)
    costs(grid,feasible)
    comparisons(folder,grid,feasible)
    tickets(folder)
    cash(folder)
    print("MATCH 1681 depths, 5043 book rows, 5043 pair costs, 20172 signs")
    print("MATCH 59 ticket keys, 54 actions, 9 balances, 3 rejected batches")
