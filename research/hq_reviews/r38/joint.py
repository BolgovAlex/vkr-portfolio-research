"""Приемка R37. Реальные модули на сохраненных входах, без поиска и новых заявок"""
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r37.decision import (
    ROOT, X, Q, JAN, LAST, PILOT, index, rows, read_table, emit, require, digest, text, prepare, AUTH,
)
from research.hq_reviews.r37.results.astra import proof_batch
from research.hq_reviews.r37.results.sol_1 import allocation
from research.hq_reviews.r37.results.sol_2 import single_pass as batch, process_call
from research.hq_reviews.r36.results.astra.test_accept import observe

Z = X/"r37"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]


def pins():
    refs = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in refs.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(refs)


def replay(work,bad=False):
    dest = work/("refusal" if bad else "january")
    calls = []
    def verify(slot,bound,receipt,payload):
        m = slot["model"]
        calls.append("proof_"+m)
        if bad and m=="M":
            payload = dict(payload)
            doc = json.loads(payload["candidates.json"])
            doc["search_calls"] = 3
            payload["candidates.json"] = json.dumps(doc).encode()
        with observe():
            return proof_batch.verify(ROOT,slot,bound,receipt,payload,work/"proofs")
    def analyze(slot,bound,report,**seals):
        calls.append("cash_"+slot["model"])
        state = json.loads((dest/"journal.json").read_bytes())
        require(list(state["frozen"])==list("HBM") and state["frozen"][slot["model"]]==seals,"three tables")
        for model in "HBM":
            require(digest((dest/"verified"/(model+".csv")).read_bytes())==
                    state["frozen"][model]["targets_sha256"],model,"freeze")
        return allocation.analyze(slot,bound,report,**seals)
    answer = batch.replay(ROOT,dest,verify,analyze)
    raw = (dest/"journal.json").read_bytes()
    state = json.loads(raw)
    proofs = ["proof_"+m for m in "HBM"]
    if bad:
        require(answer["status"]=="STOP" and answer["step"]=="VERIFY" and answer["reports"]["M"]["step"]=="CERTIFICATES"
                and not state["frozen"] and not answer["diagnostics"] and calls==proofs
                and sorted(f.name for f in (dest/"verified").iterdir())==["B.csv","H.csv"],"failed last book",answer["reason"])
    else:
        require(answer["status"]=="PASS" and state["status"]=="PASS" and
                calls==proofs+["cash_"+m for m in "HBM"],"January",answer["reason"],calls)
        again = batch.replay(ROOT,dest,verify,analyze)
        require(again["status"]=="STOP" and again["reason"]=="repeated_start" and
                (dest/"journal.json").read_bytes()==raw and len(calls)==6,"repeat")
    return answer


def cash_control(answer):
    control = index(rows(A/"certificates.csv"),("model","signal"))
    orders = index([r for r in rows(PILOT/"full/orders.csv") if r["signal"]==JAN],("model","security_id"))
    details = index(rows(L/"breakdown.csv"),("model","security_id"))
    additions = index(rows(L/"additions.csv"),("model",))
    accounting = index(rows(S/"january.csv"),("model",))
    require(len(control)==6 and len(orders)==34 and len(details)==58 and len(additions)==len(accounting)==3,"coverage")
    result = []
    for model in "HBM":
        report = answer["reports"][model]
        calc = answer["diagnostics"][model]
        archived = (ROOT/PILOT/"decisions"/(model+"_"+JAN)/"targets.csv").read_bytes()
        require(report["targets"]==archived and digest(archived)==control[model,JAN]["targets_sha256"]==
                calc["targets_sha256"]==accounting[model,]["targets_sha256"],model)
        targets = index(read_table(archived),("security_id",))
        diagnostic = index(calc["rows"],("security_id",))
        require(targets.keys()==diagnostic.keys(),model)
        units = {}
        for (sid,),r in diagnostic.items():
            ref = details[model,sid]
            require(all(("" if v is None else str(v))==ref[k] for k,v in r.items()),model,sid,"detail")
            require(int(orders.get((model,sid),{"signed_order":0})["signed_order"])==r["cash_limited_signed"],model,sid)
            if r["missing_buy_shares"]:
                units[sid] = Q(r["unit_with_fee_usd"])
        budget = Q(calc["unused_usd"])
        require(len(units)==7 and budget==Q(accounting[model,]["unused_usd"])==Q(calc["discarded_buy_usd"]),model)
        costs = []
        for mask in range(1<<len(units)):
            chosen = tuple(s for bit,s in enumerate(sorted(units)) if mask&(1<<bit))
            costs.append((len(chosen),sum(units[s] for s in chosen),chosen))
        size = max(n for n,v,_ in costs if v<=budget)
        winners = [(v,ids) for n,v,ids in costs if n==size and v<=budget]
        cheapest,dearest = min(winners)[0],max(winners)[0]
        five = min(v for n,v,_ in costs if n==size+1)
        extra = calc["additions"]
        ref = additions[model,]
        require(size==4==extra["max_additions"]==int(ref["max_additions"]) and five>budget,model)
        for k,v in (("cheapest",cheapest),("dearest",dearest),("next_size_min",five)):
            require(Q(extra[k+"_usd"])==v==Q(ref[k+"_usd"]),model,k)
            if k!="next_size_min":
                require((v,extra[k+"_ids"]) in winners and "|".join(extra[k+"_ids"])==ref[k+"_ids"],model,k)
        result.append(dict(model=model,signal=JAN,targets=len(targets),
                           positive=sum(int(r["target_shares"])>0 for r in targets.values()),
                           orders=sum(r["cash_limited_signed"]!=0 for r in diagnostic.values()),
                           unused_usd=text(budget),checked_subsets=len(costs),max_count=size,
                           feasible_max_sets=len(winners),cheapest_usd=text(cheapest),dearest_usd=text(dearest),
                           cheapest_five_usd=text(five),shortfall_five_usd=text(five-budget),submission="STOP"))
    require(tuple(sum(r[k] for r in result) for k in ("targets","positive","orders"))==(58,30,34),"totals")
    return result


def boundary(work):
    folder = work/"staged"
    checked = batch.prepare(ROOT,folder)
    require(checked["status"]==AUTH and checked["real_calls"]==0 and checked["submission"]=="STOP"
            and checked["real_calls"]==checked["plan"]["available_searches"] and not checked["plan"]["records"]
            and checked["fe_status"]=="STOP" and checked["last_close"]==LAST,"gate")
    result = []
    for m in "HBM":
        slot,handoff,bound = prepare(m)
        staged = process_call.bind_prepared(ROOT,folder/m,slot,handoff,bound)
        report = proof_batch.verify(ROOT,slot,bound,None,{},work/"proofs")
        cash = allocation.analyze(slot,bound,report,lock_sha256=staged.job["packet_lock_sha256"],targets_sha256=None)
        require(cash["status"]==report["status"]=="UNKNOWN" and "targets" not in report and "rows" not in cash
                and cash["submission"]=="STOP",m,"absent")
        result.append(dict(model=m,slot=slot["slot"],signal=LAST,files=len(staged.files),
                           positions=len(read_table(bound.packet.files["holdings.csv"])),
                           control=staged.commitment,command=staged.job["command_sha256"],proof=report["status"],
                           authorization=AUTH,submission="STOP",real_calls=0))
    require(sum(r["positions"] for r in result)==59 and sum(r["files"] for r in result)==39,"February")
    return result


def run(out):
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        answer = replay(work)
        n = pins()
        summary = cash_control(answer)
        replay(work,True)
        jobs = boundary(work)
    emit(out/"cash.csv",summary)
    emit(out/"jobs.csv",jobs)
    print("MATCH",n,"pins, 58 January targets (30 positive), 34 orders, 384 subsets, refusal M before cash, no restart")
    print("MATCH 39 staged files, 59 February inputs, 0 searches, 0 new orders")


if __name__=="__main__":
    run(Path(sys.argv[1]))
