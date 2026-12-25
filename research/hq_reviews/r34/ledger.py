"""Приемка R33 на 19 закрытиях. Останавливаемся до вызова задачи выбора весов"""
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r31 import chain
from research.hq_reviews.r33 import february
from research.hq_reviews.r33.results.sol_1 import intake
from research.hq_reviews.r33.results.sol_2 import carry
from research.hq_reviews.r33.results.terra_b import terms, run as rights_control

X = Path("research/hq_reviews")
Z = X/"r33"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
rows,emit,index,digest,require = chain.rows,chain.emit,chain.index,chain.digest,chain.require
text = chain.ledger.text
FIRST,LAST = february.FIRST,february.LAST
K = ("model","date")


def pins():
    refs = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in refs.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(refs)


def accept(out,m,pair,handoff,external,slot):
    account = json.loads(pair.account)
    require(account["sha256"]==external["snapshot_sha256"] and digest(pair.queue)==external["queue_sha256"]
            and external["next_slot"]==slot["slot"] and external["authorization"]==slot["authorization"]=="NOT_GRANTED",m)
    def prepare(raw,inventory_sha):
        return intake.prepare(ROOT,slot,handoff,account_bytes=raw,account_sha256=external["account_sha256"],
                              inventory_sha256=inventory_sha)
    bound = prepare(pair.account,external["inventory_sha256"])
    packet = bound.packet
    require(packet.model==m and packet.signal==LAST and bound.inventory==handoff.inventory
            and digest(bound.inventory)==external["inventory_sha256"] and
            digest(packet.files["forecast.json"])==slot["forecast_sha256"]==external["forecast_sha256"],m,"binding")
    for raw,sha in ((pair.account+b" ",external["inventory_sha256"]),(pair.account,"0"*64)):
        try:
            prepare(raw,sha)
        except intake.Refusal as error:
            require(error.status=="STOP",m,str(error))
        else:
            raise ValueError(f"{m} accepted unbound input")
    for name,obj in [("account",pair.account),("queue",pair.queue),("inventory",handoff.inventory)]:
        (out/f"{m}.{name}.json").write_bytes(obj)
    return dict(model=m,signal=LAST,slot=slot["slot"],previous=slot["previous_slot"],nav_usd=external["nav_usd"],
                account_sha256=digest(pair.account),snapshot_sha256=account["sha256"],queue_sha256=digest(pair.queue),
                inventory_sha256=digest(handoff.inventory),forecast_sha256=slot["forecast_sha256"],
                packet_lock_sha256=digest(packet.lock),binding="PASS",authorization="NOT_GRANTED",searches=0)


def amounts(a,marks):
    positions = dict(a["positions"])
    require(len(positions)==len(a["positions"])>0 and all(type(q) is int and q>0 for q in positions.values()),"positions")
    stock = {sid:Q(marks[sid])*n for sid,n in positions.items()}
    rights = {(r["security_id"],r["origin"]):(Q(r["amount"]),r["planned"]) for r in a["rights"]}
    require(len(rights)==len(a["rights"]),"duplicate rights")
    return stock,rights,dict(cash_model_usd=Q(a["cash"]),equity_usd=sum(stock.values()),
                         pending_sales_usd=sum(Q(r["net"]) for r in a["queue"]),
                         open_rights_usd=sum(x[0] for x in rights.values()))


def check_queues(model,date,control,live,reference):
    """Сверяем обе цепочки с их собственными хешами, затем каждый байт кроме двух названий источника"""
    require(digest(control)==reference,model,date,"standalone")
    expected = json.loads(control)
    count = 0
    for right in expected["ledger_state"]["rights"]:
        if FIRST<right["origin"]<=date:
            require(right["position_evidence_ref"]=="R33_COMPLETE_ACCOUNT_FIXED_HOLDINGS",model,date)
            right["position_evidence_ref"] = "R30_PINNED_ACCOUNT_PRETRADE"
            count += 1
    require(rights_control.encode(expected)==live,model,date,"queue mismatch")
    return dict(model=model,date=date,standalone_sha256=digest(control),combined_sha256=digest(live),
                bytes_equal=int(live==control),different_position_references=count,all_other_fields="MATCH")


def run(out):
    n = pins()
    schedule = index(rows(X/"r29/inputs/slots.csv"),("model","path","signal"))
    accounts = {m:february.load(m) for m in "HBM"}
    positions = {m:json.loads(pair.account)["positions"] for m,(pair,_) in accounts.items()}
    published = index(rows(S/"daily.csv"),K)
    payments = index(rows(W/"payments.csv"),K)
    limits = index(rows(L/"limits.csv"),K)
    next_data = index(rows(S/"next.csv"),("model",))
    ref = index(rows(Z/"inputs/february.csv"),("date",))
    attribution = index(rows(A/"attribution.csv"),("model","security_id"))
    all_rights = index(rows(W/"rights.csv"),("model","security_id","origin"))
    require(published.keys()==payments.keys()==limits.keys() and len(limits)==57,"dates")
    calls,results,accepted = [],[],[]
    standalone = {m:pair.queue for m,(pair,_) in accounts.items()}
    joined = []
    bundle = carry.context(ROOT).bridge.bundle
    last = {}
    for date,events,prices in february.documents():
        entry = ref[date,]
        require(entry["source_sha256"]==digest(events) and entry["prices_sha256"]==digest(prices),date)
        marks = json.loads(prices)["marks"]
        for m in "HBM":
            k = m,date
            row,p,l = published[k],payments[k],limits[k]
            pair,pin = accounts[m]
            before = pin
            require(l["status"]=="PASS" and p["source_sha256"]==l["source_sha256"]==digest(events)
                    and l["prices_sha256"]==digest(prices) and p["queue_before_sha256"]==digest(standalone[m]),k)
            if date!=FIRST:
                slot = schedule[m,"nominal",february.JAN]
                held = dict(positions[m])
                pos = {s:held.get(s,0) for s in bundle.catalog.universe[slot["signal"]]}
                standalone[m],_,_,_ = rights_control.process_day(
                    bundle,terms,slot,date,events,entry["source_sha256"],standalone[m],digest(standalone[m]),pos)
                def provider(s,d,src,h):
                    require((s,d,src,h)==(slot,date,events,entry["source_sha256"]),k,"wrong source")
                    calls.append(k)
                    return terms.provide(s,d,src,h)
                step = carry.advance(ROOT,slot,date,pair,pin,source_day=events,source_sha256=entry["source_sha256"],
                           prices_day=prices,prices_sha256=entry["prices_sha256"],provider=provider)
                require(step.status=="PASS" and step.committed and not step.outcomes and step.through==date,k,step.issues)
                pair,pin = step.snapshots,step.pin
                accounts[m] = pair,pin
                require(before.date==row["previous_date"] and before.account_sha256==row["account_before_sha256"]
                        and before.queue_sha256==row["queue_before_sha256"] and (step.handoff is not None)==(date==LAST),k)
            joined.append(check_queues(m,date,standalone[m],pair.queue,p["queue_after_sha256"]))
            a = json.loads(pair.account)
            require(digest(pair.account)==pin.account_sha256==row["account_sha256"] and
                    digest(pair.queue)==pin.queue_sha256==row["queue_sha256"]
                    and a["as_of"]==date and a["positions"]==positions[m] and a["sha256"]==row["snapshot_sha256"],k)
            stock,rights,book = amounts(a,marks)
            expected = {(sid,t):(Q(x["amount_usd"]),x["planned_date"]) for (model,sid,t),x in all_rights.items()
                        if model==m and t<=date and (not x["paid_date"] or x["paid_date"]>date)}
            require(expected==rights and len(rights)==int(p["open_right_count"]),k,expected,rights)
            nav = sum(book.values())
            gain,paid = Q(p["new_right_usd"]),Q(p["payment_usd"])
            require(nav==Q(row["nav_usd"]) and all(Q(row[name])==v for name,v in book.items()) and
                    gain==Q(row["new_rights_usd"]) and paid==Q(row["cash_payments_usd"]) and
                    Q(p["open_right_usd"])==book["open_rights_usd"],k,"cash")
            if m in last:
                old,prior = last[m]
                require(nav-prior==book["equity_usd"]-old["equity_usd"]+gain==Q(row["nav_change_usd"]) and
                        book["cash_model_usd"]-old["cash_model_usd"]==paid+old["pending_sales_usd"]-book["pending_sales_usd"]
                        and book["open_rights_usd"]-old["open_rights_usd"]==gain-paid,k,"transition")
            last[m] = book,nav
            largest = max(stock.values())
            names = sorted(s for s,v in stock.items() if v==largest)
            require(names==sorted(json.loads(l["tightest_security_ids"])) and
                    book["equity_usd"]*5/4==Q(l["nav_80_usd"]) and largest*10==Q(l["nav_10_usd"]) and
                    max(largest*10,book["equity_usd"]*5/4)==Q(l["min_nav_usd"]),k,"limits")
            bad = sorted(attribution[m,s]["symbol"] for s,v in stock.items() if 10*v>nav)
            results.append(dict(model=m,date=date,nav_usd=text(nav),equity_usd=text(book["equity_usd"]),
                        cash_usd=text(book["cash_model_usd"]),pending_usd=text(book["pending_sales_usd"]),
                        rights_usd=text(book["open_rights_usd"]),new_rights_usd=text(gain),paid_usd=text(paid),
                        stock_margin_usd=text(nav*4/5-book["equity_usd"]),issue_margin_usd=text(nav/10-largest),
                        binding="|".join(attribution[m,s]["symbol"] for s in names),above_10="|".join(bad),
                        authorization="NOT_GRANTED"))
            if date==LAST:
                accepted.append(accept(out,m,pair,step.handoff,next_data[m,],schedule[m,"nominal",LAST]))
    require(len(calls)==len(set(calls))==54 and len(results)==57 and len(accepted)==3 and
            len(all_rights)==27 and sum(x["paid_date"]!="" for x in all_rights.values())==9,"coverage")
    emit(out/"queues.csv",joined)
    emit(out/"daily.csv",results)
    emit(out/"next.csv",accepted)
    print("MATCH",n,"inputs, 54 direct calls, 57 NAV, 27 rights, 3 OWN packets before search, 6 rejected changes")


if __name__=="__main__":
    run(Path(sys.argv[1]))
