"""Штабная сверка TEST_ONLY на закрепленных данных R31. Выдает только счетчики"""
from pathlib import Path
import json

from research.hq_reviews.r31.results.sol_1 import own
from research.hq_reviews.r31.results.astra.contract import encode
from research.hq_reviews.r31.chain import ROOT,require,index,rows,digest

Y = Path(__file__).resolve().parent
X = Path("research/hq_reviews")
SOURCE = X/"r31/results/astra/output/test_only.json"


def audit(slot,account,raw,previous,targets,decision,origin,*,real_limit):
    # Здесь допустимы только шесть опубликованных наблюдений с нулевым реальным бюджетом
    ref = (ROOT/SOURCE).read_bytes()
    pins = index(rows(Y/"inputs/kit.csv"),("path",))
    require(digest(ref)==pins[str(SOURCE),]["sha256"],"journal pin")
    doc = json.loads(ref)
    o = json.loads(origin)
    require(encode(real_limit)==encode(own.ZERO_BUDGET) and o["scope"]==doc["scope"]=="TEST_ONLY"
            and o["authorization"]==doc["authorization"]==slot["authorization"]=="NOT_GRANTED","closed")
    i = int(slot["slot"])-1
    require(0<=i<6 and o["attempt_sha256"]==doc["journal"]["attempt_sha256"],"attempt")
    begin,end = doc["journal"]["events"][2*i:2*i+2]
    result = doc["results"][i]
    require(o["begin"]==begin and o["end"]==end and slot==begin["slot"] and begin["mode"]=="OWN"
            and begin["remaining"]==dict(decisions=72-i,kelly=192-4*(i-i//3),markowitz=96-4*(i//3))
            and end["begin_sha256"]==digest(encode(begin))==result["begin_sha256"]
            and digest(encode(end))==result["end_sha256"],"unchanged events")
    require(result["response_binding"]==result["certificate_status"]==end["status"]=="PASS"
            and result["certificates"]==4 and not result["decision_issued"] and result["searches"]==0
            and result["submission"]=="STOP" and result["provenance_status"]=="UNKNOWN","diagnostic only")
    app = own.Inputs(ROOT)
    bound = app.bind_own(account,raw,digest(raw))
    inv = dict(ledger_sha256=digest(raw),bound_sha256=bound.inventory_sha256,
               packet_lock_sha256=digest(bound.packet.lock))
    require(inv==result["inventory"] and end["targets_sha256"]==digest(targets)==result["targets_sha256"]
            and decision==encode(dict(slot=slot,mode="OWN",**inv,targets_sha256=digest(targets)))
            and digest(decision)==o["decision_sha256"],"target bytes or account")
    prior = None
    if i>=3:
        older = doc["journal"]["events"][2*(i-3)]
        link = index(rows(X/"r30/results/sol_2/output/handoffs.csv"),("model","signal"))[slot["model"],slot["signal"]]
        previous_slot = older["slot"]
        require(previous_slot["model"]==slot["model"] and previous_slot["path"]==slot["path"]
                and previous_slot["slot"]==slot["previous_slot"] and
                previous==dict(slot=previous_slot,snapshot_sha256=link["snapshot_sha256"],
                               inventory_sha256=inv["ledger_sha256"]),"previous close")
        prior = dict(previous,end_sha256=doc["results"][i-3]["end_sha256"])
    else:
        require(previous is None,"first")
    require(begin["previous_sha256"]==(prior and prior["end_sha256"]) and
            origin==encode(dict(scope="TEST_ONLY",authorization="NOT_GRANTED",
                                attempt_sha256=doc["journal"]["attempt_sha256"],decision_sha256=digest(decision),
                                previous=prior,begin=begin,end=end)),"exact previous proof and envelope")
    # Сравниваем только арифметику с известным срезом. Нет документа решения или подачи на выходе
    diag = own._diagnostics(app,account,targets,slot)
    table = index(diag["rows"],("security_id",))
    source = X/"r25/pilot/nominal/full/orders.csv"
    submitted = {r["security_id"]:int(r["signed_order"]) for r in rows(source)
                 if r["model"]==slot["model"] and r["signal"]==slot["signal"]}
    amounts = {sid:r["cash_limited"] for (sid,),r in table.items() if r["cash_limited"]}
    require(amounts==submitted and len(table)==result["size"],"fixed order check")
    return len(amounts)
