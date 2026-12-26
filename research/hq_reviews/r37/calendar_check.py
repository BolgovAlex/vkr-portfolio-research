"""Проверка календаря и открытых прав. Платежи и новые состояния счета не создаются"""
from collections import Counter
from datetime import date
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r37.decision import X, W, Q, index, rows, emit, require

D20 = Path("research/individual_d20/dividend_register.csv")
KEY = ("signal","origin","security_id","event_type")


def classify(plan,sessions):
    if not plan:
        return ("UNKNOWN",)*3
    if plan<min(sessions) or plan>max(sessions):
        return "OUTSIDE_WINDOW","NOT_LOOKED_UP","NOT_LOOKED_UP"
    if plan in sessions:
        return "ON_SESSION","NOT_APPLICABLE","NOT_APPLICABLE"
    return "BETWEEN_SESSIONS",max(d for d in sessions if d<plan),min(d for d in sessions if d>plan)


def run(out):
    sessions = {k[0]:r["signal"] for k,r in index(rows(X/"r25/inputs/sessions.csv"),("date",)).items()}
    require((len(sessions),min(sessions),max(sessions))==(252,"2020-01-02","2020-12-30"),"calendar")
    events = index(rows(X/"r25/results/terra_b/final/events.csv"),("signal","date","security_id","event_type"))
    calendar = index(rows(W/"calendar.csv"),KEY)
    excluded = index(rows(W/"unresolved.csv"),KEY)
    gaps = index(rows(W/"gaps.csv"),KEY+("record_type","model"))
    prior = index(rows(X/"r34/results/terra_b/output/prior.csv"),("model","origin","security_id"))
    terms = index([dict(r,line=i) for i,r in enumerate(rows(D20),2)],("security_id","ex_date"))
    require(len(events)==152 and len(calendar)==151 and len(excluded)==1 and
            calendar.keys()|excluded.keys()==events.keys() and len(prior)==18 and len(gaps)==36,"coverage")
    counts,between,matched,opened = Counter(),[],set(),set()
    for key,source in events.items():
        signal,origin,sid,kind = key
        require(sessions[origin]==signal,key)
        if kind!="dividends":
            require(key in excluded and excluded[key]["symbol"]=="PFE" and excluded[key]["source_usability"]=="STOP"
                    and (*key,"UNRESOLVED_SPLIT_EVENT","NOT_EVALUATED") in gaps,key)
            continue
        r = calendar[key]
        plan = source["scheduled_date"]
        status,left,right = classify(plan,sessions)
        counts[status] += 1
        require((r["calendar_class"],r["previous_session"],r["next_session"])==(status,left,right) and
                r["planned_date"]==(plan or "UNKNOWN") and r["symbol"]==source["source_symbol"]
                and r["source_status"]==source["source_status"] and r["source_usability"]==source["usability"]
                and r["actual_payment"]==r["cash_available"]=="UNKNOWN",key)
        if status=="UNKNOWN":
            require((*key,"UNKNOWN_PLAN_EVENT","NOT_EVALUATED") in gaps,key)
        if status=="BETWEEN_SESSIONS":
            item = gaps[*key,"BETWEEN_EVENT","NOT_EVALUATED"]
            require((item["previous_session"],item["next_session"])==(left,right),key)
            linked = {m:prior[m,origin,sid]["amount_usd"] if (m,origin,sid) in prior else "UNKNOWN" for m in "HBM"}
            between.append(dict(symbol=r["symbol"],security_id=sid,origin=origin,planned_date=plan,
                                weekday=date.fromisoformat(plan).isoweekday(),previous_session=left,next_session=right,
                                D20=item["d20_match"],issuer_period=item["d20_issuer_paid_period"],
                                issuer_day=item["d20_issuer_paid_date"],**linked,
                                account_credit="UNKNOWN",cash_available="UNKNOWN"))
    for k,g in gaps.items():
        signal,origin,sid,kind,role,model = k
        require(k[:4] in events and g["actual_account_credit"]==g["actual_cash_available"]=="UNKNOWN",k)
        if role=="UNRESOLVED_SPLIT_EVENT":
            continue
        src = calendar[k[:4]]
        require(all(g[name]==src[name] for name in ("symbol","planned_date","calendar_class")),k)
        if (sid,origin) in terms:
            d = terms[sid,origin]
            require(g["d20_match"]=="MATCH" and g["d20_source"]==str(D20)+":L"+str(d["line"]) and
                    d["symbol"]==g["symbol"] and d["scheduled_pay_date"]==g["d20_planned_date"] and
                    d["issuer_paid_period"]==g["d20_issuer_paid_period"] and
                    d["issuer_paid_date"]==g["d20_issuer_paid_date"]=="UNKNOWN",k)
            matched.add((sid,origin))
        else:
            require(g["d20_match"]=="NOT_FOUND_IN_D20",k)
        if role=="OPEN_RIGHT":
            record = model,origin,sid
            p = prior[record]
            require(g["prior_open_status"]=="OPEN" and g["book_reachability"]==p["book_reachability"]=="STOP_2020_03_02"
                    and g["open_quantity"]==p["quantity_before"] and g["planned_date"]==p["planned_date"]
                    and Q(g["open_amount_usd"])==Q(p["amount_usd"])==int(p["quantity_before"])*Q(src["cash_per_share_usd"]),k)
            opened.add(record)
    require(opened==prior.keys() and len(matched)==6 and len(between)==4,"links")
    require([(r["symbol"],r["H"],r["B"],r["M"]) for r in between]==
            [("FE","68.25","0","64.35")]+[("D","UNKNOWN","UNKNOWN","UNKNOWN")]*3,"claims")
    ref = {r["category"]:int(r["count"]) for r in rows(W/"summary.csv")}
    require(counts=={"ON_SESSION":121,"BETWEEN_SESSIONS":4,"UNKNOWN":13,"OUTSIDE_WINDOW":13} and
            all(ref[k]==n for k,n in counts.items()),"counts")
    emit(out/"between.csv",between)
    print("MATCH 252 sessions, 151 dividend events, PFE separate, 4 non-session dates, 18 open rights, 6 D20 keys")


if __name__=="__main__":
    run(Path(sys.argv[1]))
