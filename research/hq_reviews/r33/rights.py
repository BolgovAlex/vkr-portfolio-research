"""Денежные последствия условного остатка на дату права. Отдельный пример на каждое событие"""
from fractions import Fraction
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r33.direct import X,Z,S,V,W,day,terms,source_days,index,rows,emit,digest,require,text,ROOT,bridge

K = ("signal","date","security_id")
U = ("event_signal","event_date","security_id")


def sources(out):
    b = bridge.Bridge(ROOT)
    control = index(rows(W/"terms.csv"),K[:2])
    expected = index(rows(S/"event_only.csv"),K[:2])
    flags = index(rows(Z/"inputs/events.csv"),K)
    observed = set()
    result = []
    for anchor,packet in source_days.prepare():
        t,d = key = anchor["signal"],anchor["date"]
        c = control[key]
        pin = anchor["source_sha256"]
        require(digest(packet)==pin==c["source_sha256"],key)
        if anchor["example"]=="SHORT":
            continue
        r = day.check_source(b,b.signals["nominal","H",t],d,packet,pin,terms.provide)
        other = expected[key]
        require(r.reply_matches and digest(r.terms)==c["terms_sha256"]==other["terms_sha256"] and
                r.admitted==int(c["admitted_records"])==int(other["admitted"]) and
                r.records==r.admitted+len(r.blocked)==int(c["source_records"]) and
                len(r.blocked)==len(r.issues)==int(c["blocked_records"])>0 and
                all(i["status"]=="STOP" and i["reason"]=="source_stop_before_quantity" for i in r.issues),key)
        for sid,kind in r.blocked:
            issue = t,d,sid
            flag = flags[issue]
            require(flag["source"]=="STOP" and issue not in observed and
                    (sid+":"+kind) in c["blocked_keys"].split("|"),issue)
            observed.add(issue)
            result.append(dict(signal=t,date=d,security_id=sid,symbol=flag["symbol"],event_type=kind,
                    admitted_on_date=r.admitted,blocked_on_date=len(r.blocked),group=flag["group"],
                    supplier="TERRA_B",consumer="SOL_2",source="STOP",amount_available="UNKNOWN",
                    account_advanced=0,authorization="NOT_GRANTED"))
    require(observed==flags.keys() and len(expected)==13 and len(flags)==14,"source coverage")
    emit(out/"blocks.csv",result)


def rights(out):
    events = index(rows(Z/"inputs/events.csv"),K)
    allowed = {k:r for k,r in events.items() if r["group"]=="EXIT_CASH"}
    basis = index(rows(X/"r31/results/terra_b/output/dependencies.csv"),K)
    excluded = index(rows(V/"excluded.csv"),U)
    require(events.keys()-allowed.keys()==excluded.keys() and len(allowed)==10,"scope")
    attempts = [r for r in rows(X/"r31/results/terra_a/output/bounds.csv") if r["record_type"]=="ATTEMPT"]
    prices = {k:[] for k in allowed}
    for r in attempts:
        k = tuple(r[name] for name in U)
        if k in prices:
            require(r["mark_status"]==r["price_status"]=="CONDITIONAL" and r["attempt_date"]<k[1],k)
            prices[k].append((Fraction(r["price_usd"]), ceil(Fraction(r["mark_usd"])*95)))
    require(sum(map(len,prices.values()))==42,"opportunities")
    samples = index(rows(V/"residuals.csv"),U+("common_drop_bp","initial_shares","fill_fraction"))
    budgets = rows(Z/"inputs/budgets.csv")
    require(len(samples)==810 and len(budgets)==9,"grid")
    result = []
    for k,item in allowed.items():
        src = basis[k]
        amount = Fraction(item["right_per_share_if_held_usd"])
        require(amount==Fraction(src["rate_per_share_candidate"])>0 and src["source_status"]=="STOP"
                and src["planned_date_candidate"]>item["boundary"] and src["available_cash"]=="UNKNOWN",k)
        for budget in budgets:
            bp = budget["common_drop_bp"]
            hits = sum(p*(10000-int(bp))>=100*limit for p,limit in prices[k])
            require((hits>0)==(int(bp)<int(item["all_loss_bp"])),k,bp)
            for start in (1,10,100):
                for f in ("1","9/10","1/2"):
                    r = samples[*k,bp,str(start),f]
                    left = start
                    for _ in range(hits):
                        left = ceil(left*(1-Fraction(f)))
                    continuous = start*(1-Fraction(f))**hits
                    require(hits==int(r["eligible_opportunities"]) and int(r["unknown_opportunities"])==0 and
                            left==int(r["integer_residual"])==int(r["cap_min_integer"]) and
                            start==int(r["cap_max_integer"]) and continuous==Fraction(r["continuous_residual"])
                            and left-continuous==Fraction(r["lot_effect"]) and r["cap_guaranteed_zero"]=="NO",k,bp,f)
                    result.append(dict(signal=k[0],date=k[1],security_id=k[2],symbol=item["symbol"],
                            drop_bp=bp,initial=start,fraction=f,price_pass=hits,residual=left,
                            candidate_right_usd=text(amount*left),continuous_right_usd=text(amount*continuous),
                            rounding_delta_usd=text(amount*(left-continuous)),
                            cap_min_usd=text(amount*left),cap_max_usd=text(amount*start),
                            boundary=item["boundary"],planned=src["planned_date_candidate"],
                            source="STOP",actual_cash="UNKNOWN",scope="TEST_ONLY",authorization="NOT_GRANTED"))
    emit(out/"rights.csv",result)
    print("MATCH 13 separate sessions, 14 source stops and 810 conditional residuals")


if __name__=="__main__":
    sources(Path(sys.argv[1]))
    rights(Path(sys.argv[1]))
