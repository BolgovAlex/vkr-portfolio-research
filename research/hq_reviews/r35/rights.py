"""Два отказа на входе 02.03 и отдельная зависимость от цены и ставки DTE"""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r30.results.terra_b import session
from research.hq_reviews.r34.ledger import carry
from research.hq_reviews.r34.march import OPEN, sources
from research.hq_reviews.r34.results.terra_b import terms, prior
from research.hq_reviews.r34.results.sol_2 import exposure, fe
from research.hq_reviews.r35.decision import (
    ROOT, X, Z, W, S, Q, LAST, digest, emit, index, require, rows, text,
)

FE,DTE = "CUSIP.337932107","CUSIP.233331107"
DAY = "2020-03-13"


def matches(row,ref):
    return {k:str(v) for k,v in row.items()}==ref


def tapes(slots):
    ref = index(rows(Z/"inputs/march.csv"),("date",))
    events = index(rows(W/"calendar.csv"),("date","security_id"))
    inputs = list(sources())
    require(len(inputs)==len(ref)==len(set(dt for dt,_ in inputs))==22,"days")
    seen = set()
    for dt,data in inputs:
        pin = ref[dt,]["source_sha256"]
        require(digest(data)==pin and dt in [k[0] for k in events],dt)
        original = json.loads(data)["events"]
        require(len(original)==int(ref[dt,]["events"]),dt)
        expected = [r for (d,_),r in events.items() if d==dt]
        require(all(r["source_sha256"]==pin and r["new_right_created"]=="NO" and
                    r["actual_credit"]==r["cash_available"]=="UNKNOWN" for r in expected),dt)
        if not original:
            require(len(expected)==1 and expected[0]["row_type"]=="EMPTY_DAY",dt)
            seen.add((dt,""))
        admitted = []
        blocked = []
        for source in original:
            sid = source["security_id"]
            seen.add((dt,sid))
            r = events[dt,sid]
            require(r["source_status"]==source["source_status"] and
                    r["future_quantity"]==r["future_amount_usd"]=="UNKNOWN",dt,sid)
            if (dt,sid)==(DAY,DTE):
                require(source["cash_failure"]=="True" and r["provider_status"]=="STOP" and
                        r["per_share_usd"]==r["planned_date"]=="UNKNOWN",dt,sid)
                blocked.append((sid,"dividends"))
            else:
                require(r["provider_status"]=="CONDITIONAL" and source["scheduled_date"]==r["planned_date"] and
                        Q(source["cash_per_share_usd"])==Q(r["per_share_usd"]),dt,sid)
                admitted.append((sid,dt,Q(r["per_share_usd"]),r["planned_date"]))
        for slot in slots.values():
            response = terms.provide(slot,dt,data,pin)
            body = json.loads(response["terms"])
            actual = [(r["security_id"],r["origin"],Q(r["per_share"]),r["planned"]) for r in body["terms"]]
            require(body["date"]==dt and body["complete"] is True and body["signal"]==LAST and
                    body["authorization"]=="NOT_GRANTED" and actual==admitted and response["blocked"]==blocked,dt)
    require(events.keys()==seen and sum(bool(k[1]) for k in seen)==10,"events")
    return dict(inputs)[DAY],ref[DAY,]["source_sha256"]


def run(out):
    next_data = index(rows(Z/"inputs/next.csv"),("model",))
    schedule = index(rows(X/"r29/inputs/slots.csv"),("slot",))
    slots = {m:schedule[next_data[m,]["slot"],] for m in "HBM"}
    bridge = carry.context(ROOT).bridge
    past = index(rows(W/"prior.csv"),("model","security_id","origin"))
    checks = index(rows(W/"checks.csv"),("model","case"))
    gates = index(rows(S/"fe.csv"),("model",))
    tests = index(rows(S/"exposure.csv"),("model","sold_shares"))
    require((len(past),len(checks),len(gates),len(tests))==(18,6,3,69),"controls")
    data,pin = tapes(slots)
    results = []
    calls = []
    for m,slot in slots.items():
        ref = next_data[m,]
        raw,queue = [(ROOT/Z/"inputs"/f"{m}.{kind}.json").read_bytes() for kind in ("account","queue")]
        require((digest(raw),digest(queue))==(ref["account_sha256"],ref["queue_sha256"]),m)
        book = ledger.restore(json.loads(raw),None,expected_sha256=ref["snapshot_sha256"])
        opened = {(r["security_id"],r["origin"]):r for r in json.loads(queue)["ledger_state"]["rights"]
                  if r["status"]=="OPEN"}
        require(len(book.rights)==len(opened)==6,m)
        for right in book.rights:
            key = right.security_id,right.origin
            r = past[m,*key]
            require(Q(r["amount_usd"])==right.amount==Q(opened[key]["amount_usd"]) and
                    r["planned_date"]==right.planned==opened[key]["scheduled_date"] and
                    r["payment_date"]==r["actual_credit"]==r["cash_available_date"]==r["cash_available_amount"]=="UNKNOWN"
                    and r["book_reachability"]=="STOP_2020_03_02",m,key)
        gate = fe.inspect_due(book,json.loads(queue),bridge.calendar)
        require(matches(gate,gates[m,]),m,"fe")
        for sale in (False,True):
            stop = prior.isolated_step(ROOT,session,bridge,slot,raw,queue,hypothetical_sale=sale)
            row = checks[m,stop["case"]]
            require(all(str(v)==row[k] for k,v in stop.items()) and Q(row["amount_usd"])==Q(gate["right_usd"]) and
                    stop["status"]==gate["terra_b_status"]=="STOP" and
                    stop["reason"]==gate["terra_b_reason"]=="overdue_open_right",m,"overdue")
        # Пустые тестовые поля после проверки срока не должны быть прочитаны
        try:
            ledger.advance(book,bridge.calendar,ledger.Session(OPEN,(),(),{},True))
        except ledger.LedgerError as exc:
            err = exc.issue
            require(err["status"]==gate["ledger_status"]=="UNKNOWN" and err["security_id"]==FE and
                    err["origin"]==gate["origin"] and err["reason"]==gate["ledger_reason"]=="unproved_due_payment",err)
        else:
            raise ValueError(f"{m} missing payment accepted")
        require((digest(raw),digest(queue))==(ref["account_sha256"],ref["queue_sha256"]),m)
        initial = dict(book.positions)[DTE]
        def provider(current,dt,doc,sha):
            require((current,dt,doc,sha)==(slot,DAY,data,pin),m,"provider")
            calls.append(m)
            return terms.provide(current,dt,doc,sha)
        for sold in [*range(initial+1),None]:
            item = exposure.assess(m,sold,data,pin,provider)
            remaining = initial-sold if sold is not None else "UNKNOWN"
            require(matches(item,tests[m,str(sold) if sold is not None else "UNKNOWN"]) and
                    item["price_coefficient"]==item["rate_coefficient"]==item["remaining_shares"]==remaining and
                    item["provider_status"]=="PASS" and item["price_admissible"]=="UNKNOWN" and
                    item["event_source_status"]=="STOP" and item["account_advanced"]==0 and
                    item["price_dependency"]==item["new_right_dependency"]==
                    ("ZERO_COEFFICIENT" if remaining==0 else "UNKNOWN"),m,sold)
        results.append(dict(model=m,last_close=LAST,fe_origin=gate["origin"],fe_plan=gate["planned_date"],
                        fe_usd=gate["right_usd"],open_rights_usd=text(sum(r.amount for r in book.rights)),
                        queue_status=stop["status"],cash_evidence=err["status"],dte_shares=initial,
                        sold_cases_including_unknown=initial+2,positive_residual_cases=initial,
                        both_coefficients_zero=1,unknown_residual_cases=1,account_advanced=0))
    require(len(calls)==69,"direct calls")
    emit(out/"dependencies.csv",results)
    print("MATCH 18 rights, 6 queue STOP, 3 cash UNKNOWN, 22 documents, 69 direct exposures")


if __name__=="__main__":
    run(Path(sys.argv[1]))
