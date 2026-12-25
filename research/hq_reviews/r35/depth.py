"""Проверка 11 условных выходов. Известный заранее просмотр цен остается нарушением"""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r34.march import OPEN
from research.hq_reviews.r35.decision import (
    ROOT, HERE, X, V, K, Q, LAST, emit, index, require, rows, text,
)


def run(out):
    frozen = (out/"limits.csv").read_bytes()
    require(frozen==(HERE/"inputs/limits.csv").read_bytes()==(ROOT/V.parent/"FROZEN_LIMITS.csv").read_bytes()
            ==(ROOT/V/"limits.csv").read_bytes(),"limit mismatch")
    control = json.loads((ROOT/V/"summary.json").read_bytes())
    require(control["historical_sequence_status"]=="FAIL_PRICE_VIEW_BEFORE_FREEZE" and
            control["earlier_price_view_before_limit_publication"] is True,"sequence")
    limits = index(rows(out/"limits.csv"),K)
    deps = index(rows(out/"dependencies.csv"),("model",))
    ids = {sid for _,_,sid in limits}
    quotes = index([p for p in rows(X/"r25/results/terra_a/closes.csv")
                    if p["signal"]==LAST and p["date"]==OPEN and p["security_id"] in ids],("security_id",))
    depth = index(rows(V/"depth.csv"),(*K,"scenario"))
    require(len(limits)==11 and len(depth)==33 and len(quotes)==4,"sample")
    result = []
    for key,item in limits.items():
        m,_,sid = key
        source = quotes[sid,]
        price = Q(source["admissible_close_usd"])
        q = int(item["shares"])
        limit = Q(int(item["sell_limit_cents"]),100)
        require(source["admissible"]=="OK" and price>limit>0 and q>0,key)
        last = int(10000*(price-limit)/price)
        for scenario,decline in (("baseline",0),("last_admissible",last),("first_inadmissible",last+1)):
            ref = depth[*key,scenario]
            p = price*(1-Q(decline,10000))
            require(all(ref[k]==v for k,v in item.items()) and ref["price_date"]==OPEN and
                    ref["source_status"]==source["source_status"] and ref["admissible"]=="OK" and
                    (int(ref["last_admissible_bps"]),int(ref["first_inadmissible_bps"]))==(last,last+1) and
                    (int(ref["decline_bps"]),Q(ref["first_price_usd"]),Q(ref["scenario_price_usd"]))==(decline,price,p)
                    and ref["actual_execution"]==ref["observed_depth"]==ref["actual_slippage"]=="UNKNOWN",key,scenario)
            if p<limit:
                require(scenario=="first_inadmissible" and ref["limit_relation"]=="BELOW" and
                        ref["depth_assumption"]=="OUTSIDE_LIMIT" and
                        ref["required_first_shares"]==ref["worst_bps"]=="UNKNOWN",key)
                continue
            require(scenario!="first_inadmissible" and p>limit and ref["limit_relation"]=="ABOVE" and
                    ref["depth_assumption"]=="CONDITIONAL_FULL_TO_LIMIT",key)
            costs = [10000*(q-k)*(p-limit)/(p*q) for k in range(q+1)]
            need = next(k for k,c in enumerate(costs) if c<=10)
            require(int(ref["required_first_shares"])==need and Q(ref["worst_bps"])==costs[need],key)
            if need:
                require(int(ref["previous_first_shares"])==need-1 and Q(ref["previous_worst_bps"])==costs[need-1]>10,key)
            else:
                require(ref["previous_first_shares"]==ref["previous_worst_bps"]=="NOT_APPLICABLE",key)
            if scenario=="baseline":
                primary,one = need,costs[q-1]
            else:
                edge,edge_need = p,need
        if item["symbol"]=="DTE":
            require(q==int(deps[m,]["dte_shares"]) and primary==q and deps[m,]["both_coefficients_zero"]=="1",key)
        result.append(dict(model=m,security_id=sid,symbol=item["symbol"],shares=q,first_usd=text(price),
                       limit_usd=text(limit),min_at_first=primary,one_at_limit_bp=str(one),
                       one_at_limit_within_10=int(one<=10),last_bp=last,last_price_usd=text(edge),
                       min_at_last_price=edge_need,first_outside_bp=last+1,
                       historical_sequence=control["historical_sequence_status"],execution="UNKNOWN",slippage="UNKNOWN"))
    emit(out/"depth.csv",result)
    print("MATCH 11 limits, 33 scenarios, first-price-only",sum(int(x["shares"]==x["min_at_first"]) for x in result),
          "of 11, historical sequence FAIL")


if __name__=="__main__":
    run(Path(sys.argv[1]))
