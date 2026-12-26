"""Проверка попарных разностей NAV на 28.02.2020. Счета и даты выплат не меняются"""
from collections import defaultdict
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r38.joint import X, W, Q, index, rows, emit, require, text

KEY = ("model","security_id","origin")


def run(out):
    source = index(rows(X/"r34/results/terra_b/output/prior.csv"),KEY)
    money = index(rows(X/"r35/inputs/books.csv"),("model",))
    terms = index(rows(W/"rights.csv"),KEY)
    ranges = index(rows(W/"ranges.csv"),("pair","scope","coupling"))
    witness = index(rows(W/"witnesses.csv"),("range_id","target","security_id","origin","coefficient_model"))
    require(source.keys()==terms.keys() and len(source)==18 and len(ranges)==12 and len(witness)==324,"coverage")
    events = defaultdict(dict)
    for (m,sid,day),r in source.items():
        t = terms[m,sid,day]
        require(all(r[k]==t[k] for k in ("symbol","planned_date","quantity_before","amount_usd","book_reachability"))
                and t["actual_credit"]==t["cash_available_date"]==t["cash_available_amount"]=="UNKNOWN",sid)
        events[sid,day][m] = Q(r["amount_usd"])
    require(len(events)==6 and all(set(e)==set("HBM") for e in events.values()),"rights")
    nav = {}
    for model in "HBM":
        r = money[model,]
        nav[model] = Q(r["cash_usd"])+Q(r["equity_usd"])+sum(e[model] for e in events.values())
        require(nav[model]==Q(r["nav_usd"]),model,"balance")
    result,seen = [],set()
    for (pair,scope,coupling),r in ranges.items():
        a,b = pair.split("-")
        base = nav[a]-nav[b]
        common = coupling=="COMMON_BY_EVENT"
        coefs = {}
        for (sid,day),e in events.items():
            if scope=="FE_ONLY" and source[a,sid,day]["symbol"]!="FE":
                continue
            if common:
                coefs[sid,day,"ALL"] = e[b]-e[a]
            else:
                coefs[sid,day,a],coefs[sid,day,b] = -e[a],e[b]
        # При фиксированных остальных коэффициентах разность линейна по каждому
        terms_nonzero = [v for v in coefs.values() if v]
        corners = [base+sum(i*v for i,v in zip(bits,terms_nonzero))
                   for bits in product((0,1),repeat=len(terms_nonzero))]
        low,high = min(corners),max(corners)
        require((base,low,high)==tuple(Q(r[name+"_usd"]) for name in ("baseline","lower","upper")),pair,scope,coupling)
        values = dict(LOWER=low,UPPER=high)
        if low<=0<=high:
            values["EQUAL"] = Q(0)
        require(r["can_equal"]==("YES" if "EQUAL" in values else "NO"),pair)
        for label,target in values.items():
            total = base
            for (sid,day),e in events.items():
                for m in (["ALL"] if common else "HBM"):
                    key = r["range_id"],label,sid,day,m
                    row = witness[key]
                    seen.add(key)
                    c = Q(row["coefficient"])
                    require(0<=c<=1 and Q(row["achieved_difference_usd"])==target and
                            all(Q(row[f"amount_{k}_usd"])==e[k] for k in "HBM"),key)
                    if (sid,day,m) in coefs:
                        change = c*coefs[sid,day,m]
                        require(Q(row["contribution_usd"])==change,key,"contribution")
                        total += change
                    else:
                        require(row["contribution_usd"] in ("NOT_IN_SCOPE","NOT_IN_PAIR"),key,"outside")
            require(total==target,pair,label,"witness")
        result.append(dict(pair=pair,scope=scope,coupling=coupling,baseline_usd=text(base),minimum_usd=text(low),
                           maximum_usd=text(high),can_tie=r["can_equal"],can_reverse=low<0<high,credit="UNKNOWN"))
    require(seen==witness.keys(),"all witnesses")
    emit(out/"rights.csv",result)
    print("MATCH 18 open rights, 12 ranges, 324 witness rows, possible ties",sum(t["can_tie"]=="YES" for t in result))


if __name__=="__main__":
    run(Path(sys.argv[1]))
