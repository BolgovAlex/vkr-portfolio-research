"""Как кассовая отсечка переносит эффект округления между выпусками"""
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r32.transfer import ROOT,X,L,S,JAN,rows,emit,index,require,chain
from research.hq_reviews.r31.results.sol_1 import arithmetic,own

R = X/"r25"
P = R/"pilot/nominal"
KEY = ("security_id",)
text = chain.ledger.text


def compare(out):
    app = own.Inputs(ROOT)
    states = index(rows(S/"daily.csv"),("model","date"))
    control = index(rows(L/"cash.csv"),("model","signal","case"))
    symbols = index(rows(R/"results/sol_1/output/marks.csv"),("signal","security_id"))
    lots = index([r for r in rows(L/"lots.csv") if r["model"]!="EXAMPLE"],("model","signal","security_id"))
    summary,changes = [],[]
    for model in "HBM":
        key = model,JAN
        held = {r["security_id"]:(str(2*int(r["held_shares"])),r["mark_usd"])
                for r in rows(P/"full/holdings.csv") if (r["model"],r["signal"])==key}
        targets = index(rows(P/"decisions"/f"{model}_{JAN}"/"targets.csv"),KEY)
        require(len(targets)==len(held) and states[key]["status"]=="PASS",key)
        double_cash = 2*Fraction(states[key]["cash_model_usd"])
        extra = {}
        for sid in held:
            r = lots[*key,sid]
            lo,hi = Fraction(r["relative_lower"]),Fraction(r["relative_upper"])
            require(r["status"]=="PASS" and 0<=lo<=hi<2 and
                    lo//1==hi//1==int(r["extra_lower"])==int(r["extra_upper"]),key,sid)
            extra[sid] = lo//1
        def compute(case):
            goals = {sid:(r["rule_status"],str(2*int(r["target_shares"])+(extra[sid] if case=="FLOOR_DOUBLE" else 0)))
                     for (sid,),r in targets.items()}
            values,money = arithmetic.restrict(app.r20,key,held,goals,double_cash)
            c = control[*key,case]
            require(c["status"]=="PASS" and all(Fraction(c[k])==v for k,v in money.items()),key,case)
            for field,amount in [("raw","buy_shares_before"),("cash_limited","buy_shares_after")]:
                require(sum(max(0,x[field]) for x in values)==int(c[amount]),key,field)
            return index(values,KEY),money["after_reserve_usd"]
        base,r0 = compute("DOUBLE_INTEGER")
        twice,r1 = compute("FLOOR_DOUBLE")
        detail = []
        for (sid,),a in base.items():
            b = twice[sid,]
            require(b["raw"]-a["raw"]==extra[sid],key,sid)
            change = b["cash_limited"]-a["cash_limited"]
            reserve = (max(0,b["cash_limited"])*b["limit_cents"]-max(0,a["cash_limited"])*a["limit_cents"])
            delta = Fraction(reserve,100)*app.r20.FEE_FACTOR
            detail.append(dict(model=model,signal=JAN,security_id=sid,symbol=symbols[JAN,sid]["source_symbol"],
                               target_delta=extra[sid],signed_after_delta=change,reserve_delta_usd=text(delta),
                               scope="TEST_ONLY",authorization="NOT_GRANTED"))
        require(sum(Fraction(r["reserve_delta_usd"]) for r in detail)==r1-r0,key)
        changes.extend(detail)
        summary.append(dict(model=model,signal=JAN,positions=len(held),extra_target=sum(extra.values()),
                    increased=sum(r["signed_after_delta"]>0 for r in detail),
                    decreased=sum(r["signed_after_delta"]<0 for r in detail),
                    masked=sum(r["target_delta"] and not r["signed_after_delta"] for r in detail),
                    induced=sum(not r["target_delta"] and bool(r["signed_after_delta"]) for r in detail),
                    reserve_delta_usd=text(r1-r0),scope="TEST_ONLY",authorization="NOT_GRANTED"))
    require(len(changes)==len(lots)==58,"quantity count")
    emit(out/"scale.csv",summary)
    emit(out/"changes.csv",changes)
    print("MATCH 58 January targets and 6 reserves, differences only")


if __name__=="__main__":
    compare(Path(sys.argv[1]))
