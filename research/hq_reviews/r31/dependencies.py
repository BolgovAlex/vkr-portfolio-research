"""При каких условиях денежные события могут влиять на портфель. Без новых сделок"""
from fractions import Fraction as F
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))
from research.hq_reviews.r31.chain import prev,rows,emit,index,require,V,W,Z

KEY = ("signal","date","security_id")


def threshold(item,closes):
    t,day,sid = item["signal"],item["first_close_date"],item["security_id"]
    price = closes[t,day,sid]
    c = F(item["first_close"])*100
    limit = int(item["sale_limit_cents"])
    require(price["admissible"]=="OK" and c==F(price["admissible_close_usd"])*100
            and c>=limit==-(-95*F(item["mark"])//1),t,sid,"exit")
    # Сравнение без округления измененной цены. Равенство лимиту допустимо
    first = (c-limit)*10000//c+1
    require(c*(10001-first)>=limit*10000>c*(10000-first),sid,"edge")
    return dict(signal=t,execution=day,security_id=sid,symbol=item["symbol"],
                mark_usd=item["mark"],close_usd=item["first_close"],limit_cents=limit,
                headroom_cents=str(c-limit),last_full_bp=first-1,first_below_bp=first,
                scope="ISOLATED_PRICE_THRESHOLD")


def run(out):
    gap = index(rows(Z/"inputs/gaps.csv"),KEY)
    prices = index(rows(V/"prices.csv"),KEY)
    events = index(rows(W/"blockers.csv"),KEY)
    carry = index(rows(prev.h.F/"inputs/carry.csv"),("signal","security_id"))
    closes = index(rows(prev.h.R/"results/terra_a/closes.csv"),KEY)
    require(len(gap)==43 and prices.keys()==gap.keys() and len(events)==14
            and events.keys()=={k for k,v in gap.items() if v["event"]=="STOP"},"coverage")
    for k,r in prices.items():
        g=gap[k]
        require(r["price_status"]==g["price"]=="UNKNOWN" and not r["admissible_close_usd"]
                and r["independent_market_quote"]=="NOT_ESTABLISHED"
                and r["source_close_usd"]==g["source_close_usd"] and r["event_status"]==g["event"]
                and r["possible_after"]==g["possible_after"],k,"source")
    pfe = [r for r in prices.values() if r["symbol"]=="PFE"]
    require(len(pfe)==30 and sum(r["s04_row_check"]=="SOURCE_ROW_ABSENT" for r in pfe)==21
            and sum(r["source_quote_status"]=="unresolved_price_basis" for r in pfe)==9
            and [r["date"] for r in pfe if r["basis_failure"]=="true"]==["2020-11-17"],"PFE")
    cases,exits = [],{}
    for k,e in sorted(events.items()):
        t,day,sid = k
        p = prices[k]
        c = carry[t,sid]
        require(e["baseline"]==e["source_status"]=="STOP" and e["cash_available"]=="UNKNOWN"
                and e["carry_rule"]==c["rule"] and c["possible_after"]==e["possible_stock"]==p["possible_after"]
                and day>c["first_close_date"] and p["execution_day"]=="0",k,"event")
        basis = e["type"]=="splits"
        require(basis==(p["symbol"]=="PFE") and e["synthetic_zero_status"]==("STOP" if basis else "CONDITIONAL"),k)
        if not basis:
            require(p["source_close_usd"] and p["cash_failure"].lower()=="true"
                    and F(e["candidate_per_share"])>0 and e["candidate_date"]==day,k,"cash")
        prior = ""
        if c["possible_after"]=="0":
            # Первая продажа после последней активности может состояться с задержкой
            history = sorted((s,r) for (s,i),r in carry.items() if i==sid and s<=t)
            last,exit_row = max((s,r) for s,r in history if r["rule"]=="FULL_EXIT")
            require(all(r["rule"]=="NO_POSITION" and r["possible_before"]=="0" and r["active"]=="0"
                        for s,r in history if s>last),k,"reentry")
            prior = exit_row["first_close_date"]
            exits[last,sid] = threshold(exit_row,closes)
        cases.append(dict(signal=t,date=day,security_id=sid,symbol=p["symbol"],rule=c["rule"],
                last_model_exit=prior,possible_after=c["possible_after"],source_price=p["price_status"],
                source_event=e["source_status"],raw_close_usd=p["source_close_usd"],
                amount_candidate=e["candidate_per_share"],alternative=e["alternative_date"],
                planned=e["planned_date"],old_right_per_share=e["related_cash_per_share"],
                old_right_planned=e["related_cash_planned"],synthetic_zero=e["synthetic_zero_status"],
                dependency="BASIS" if basis else ("PRICE_AND_RIGHT" if not prior else "VERIFY_ZERO"),
                authorization="NONE"))
    require(len(exits)==5 and sum(r["dependency"]=="VERIFY_ZERO" for r in cases)==10
            and sum(r["dependency"]=="PRICE_AND_RIGHT" for r in cases)==3,"partition")
    emit(out/"events.csv",cases)
    emit(out/"exits.csv",[exits[k] for k in sorted(exits)])
    print("MATCH 43 gaps, 14 source stops, 5 local sale thresholds")


if __name__=="__main__":
    run(Path(sys.argv[1]))
