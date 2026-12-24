"""При каких снижениях первых цен условный выход еще исключает новые права"""
from fractions import Fraction
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r32.transfer import Z,V,W,rows,emit,index,require

KEY = ("signal","date","security_id")
MARKET = ("event_signal","event_date","security_id")


def check_t():
    items = index(rows(W/"t_cases.csv"),("case","assumed_ex_date"))
    for name,pair in [("UNCHANGED_ONE",("0.52","0.52")),("ILLUSTRATIVE_CHANGE",("0.52","0.00")),
                      ("NO_INVARIANCE_PROOF",("0.52","UNKNOWN"))]:
        for day,want in zip(("08","09"),pair):
            item = items[name,"2020-10-"+day]
            require(item["new_right_component_at_2020_10_30"]==want and
                    item["new_right_component_08"]==("0.52" if day=="08" else "0") and
                    item["account_admission"]=="STOP" and item["available_cash"]=="UNKNOWN",name,day)


def compare(out):
    check_t()
    queue = index(rows(Z/"inputs/events.csv"),KEY)
    first = index(rows(Z/"inputs/exits.csv"),("security_id",))
    data = rows(V/"bounds.csv")
    bounds = index([r for r in data if r["record_type"]=="EVENT"],MARKET)
    attempts = index([r for r in data if r["record_type"]=="ATTEMPT"],MARKET+("attempt_signal",))
    cash = index(rows(W/"dependencies.csv"),KEY)
    tests = index(rows(W/"test_only.csv"),KEY+("scenario",))
    require(queue.keys()==bounds.keys()==cash.keys() and len(queue)==14 and
            len(attempts)==47 and {k[:3] for k in attempts}<=queue.keys(),"event keys")
    joined = []
    for key,q in queue.items():
        a,b = bounds[key],cash[key]
        require(q["source_event"]==a["source_event_status"]==b["source_status"]==b["baseline"]=="STOP"
                and q["source_price"]==a["source_price_status"]==b["actual_credit"]==b["available_cash"]=="UNKNOWN"
                and q["rule"]==a["event_rule"] and q["symbol"]==a["symbol"]==b["symbol"],key)
        pfe = q["symbol"]=="PFE"
        if pfe:
            require(b["old_right_origin"]=="2020-11-05" and b["old_right_per_prior_share"]==q["old_right_per_share"]=="0.38"
                    and b["old_right_planned"]==q["old_right_planned"]=="2020-12-01"
                    and b["new_right_at_boundary_candidate"]=="UNKNOWN",key)
        else:
            require(b["event_type"]=="dividends" and b["new_right_at_boundary_candidate"]==q["amount_candidate"]
                    and b["rate_per_share_candidate"]==q["amount_candidate"] and b["planned_new_payment_by_boundary_candidate"]=="0"
                    and b["planned_date_candidate"]==q["planned"]>b["window_end"],key)
        for scenario,want in [("zero","STOP" if pfe else "NO_NEW_CASH_CONDITIONAL"),("one","STOP"),("unknown","UNKNOWN")]:
            x = tests[*key,scenario]
            require(x["source_status"]==x["account_action"]=="STOP" and x["diagnostic_status"]==want,key,scenario)
        levels = {}
        for k,r in attempts.items():
            if k[:3]!=key:
                continue
            require(r["mark_status"]==r["price_status"]=="CONDITIONAL" and k[3]<r["attempt_date"]<q["date"],k)
            price = 100*Fraction(r["price_usd"])
            limit = ceil(95*Fraction(r["mark_usd"]))
            threshold = max(0,1+(10000*(price-limit))//price)
            require(limit==int(r["limit_cents"]) and threshold==int(r["first_not_full_bp"])==1+int(r["last_full_bp"]),k)
            levels[k[3]] = threshold
        initial = threshold = gain = ""
        active = q["rule"]=="ACTIVE"
        if active:
            require(not levels and not a["all_first_not_proven_bp"] and a["at_zero_bp"]=="UNKNOWN",key)
        else:
            base = first[q["security_id"],]
            initial = levels[base["signal"]]
            threshold = max(levels.values())
            gain = threshold-initial
            require(initial==int(base["first_below_bp"]) and threshold==levels[a["all_binding_signal"]]
                    and len(levels)==int(a["known_attempts"]) and a["unknown_attempts"]=="0"
                    and threshold==int(a["all_first_not_proven_bp"])==1+int(a["all_last_full_bp"]),key)
        joined.append(dict(signal=key[0],date=key[1],security_id=key[2],symbol=q["symbol"],
                      group="BASIS" if pfe else "ACTIVE" if active else "EXIT_CASH",
                      opportunities=len(levels),first_loss_bp=initial,all_loss_bp=threshold,gain_bp=gain,
                      best_execution=a["all_binding_date"],boundary=b["window_end"],
                      right_per_share_if_held_usd=b["new_right_at_boundary_candidate"],
                      planned_payment_by_boundary_usd=b["planned_new_payment_by_boundary_candidate"],
                      source=b["source_status"],available=b["available_cash"],scope="TEST_ONLY",authorization="NOT_GRANTED"))
    eligible = [r["all_loss_bp"] for r in joined if r["group"]=="EXIT_CASH"]
    special, = [r["all_loss_bp"] for r in joined if r["group"]=="BASIS"]
    require(len(eligible)==10 and sum(r["group"]=="ACTIVE" for r in joined)==3,"partition")
    budgets = []
    for bp in sorted({0,special,*eligible}):
        n = sum(bp<x for x in eligible)
        budgets.append(dict(common_drop_bp=bp,conditional_zero=n,exit_no_proof=10-n,active_no_conclusion=3,
                     pfe_exit_price_test="CONDITIONAL" if bp<special else "NO_PROOF",pfe_basis="STOP",
                     source_stops=len(joined),scope="TEST_ONLY",authorization="NOT_GRANTED"))
    emit(out/"events.csv",joined)
    emit(out/"budgets.csv",budgets)
    print("MATCH 14 events, 47 opportunity rows, 42 synthetic states, 6 date cases, 14 source stops")


if __name__=="__main__":
    compare(Path(sys.argv[1]))
