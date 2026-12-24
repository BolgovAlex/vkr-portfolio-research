"""Два сохраненных шага на книгу. Тестовые доказательства не управляют торговлей"""
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r30.results.sol_2 import bridge
from research.hq_reviews.r31 import chain
from research.hq_reviews.r32 import receipt
from research.hq_reviews.r31.results.astra import attempt,fixtures
from research.hq_reviews.r31.results.astra.contract import encode,coordinator
from research.hq_reviews.r31.results.sol_1 import own
from research.hq_reviews.r31.results.sol_2 import pinned,replay,rolling,source

rows,emit,index,digest,require = chain.rows,chain.emit,chain.index,chain.digest,chain.require
X = Path("research/hq_reviews")
Z = X/"r31"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
START,JAN,FEB = chain.START,chain.JAN,chain.FEB


def check_pins():
    pins = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in pins.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(pins)


def probe(folder,slot,account,raw,previous,attempt_pin,prior_end,prefix):
    """Проверить реальную пару BEGIN/END без переписывания счетчиков или выдачи документа рынку"""
    model,t = slot["model"],slot["signal"]
    bound = chain.prev.binding.bind_decision(ROOT,account,raw,digest(raw),mode="OWN")
    proofs = fixtures.recorded(ROOT,slot)
    report = attempt.step(ROOT,slot,bound,folder,attempt_sha256=attempt_pin,previous_sha256=prior_end,
                          prefix_sha256=prefix,environment=coordinator.environment(ROOT),
                          scope="TEST_ONLY",runner=lambda req: fixtures.reply(req,proofs))
    current = (folder/"state.json").read_bytes()
    require(report["prefix_sha256"]==digest(current) and report["step_status"]=="PASS" and
            report["certificates"]==4 and not report["decision_issued"] and report["searches"]==0 and
            report["provenance_status"]=="UNKNOWN" and report["submission"]=="STOP",model,t,"scope")
    begin,end = json.loads(current)["journal"]["events"][-2:]
    require(begin["slot"]==slot and begin["previous_sha256"]==prior_end and
            digest(encode(begin))==report["begin_sha256"]==end["begin_sha256"] and
            digest(encode(end))==report["end_sha256"],model,t,"journal")
    # Только после расчета Astra берем контрольные байты, поскольку интерфейс выдает лишь хеш
    targets = (ROOT/coordinator.ARCHIVE/"decisions"/f"{model}_{t}"/"targets.csv").read_bytes()
    require(digest(targets)==end["targets_sha256"]==report["targets_sha256"],model,t,"quantity control")
    stamp = dict(slot=slot,mode="OWN",**report["inventory"],targets_sha256=digest(targets))
    decision = encode(stamp)
    prior = dict(previous,end_sha256=prior_end) if previous else None
    origin = encode(dict(scope="TEST_ONLY",authorization="NOT_GRANTED",attempt_sha256=attempt_pin,
                         decision_sha256=digest(decision),previous=prior,begin=begin,end=end))
    try:
        own.build(ROOT,slot,account,raw,digest(raw),targets,decision,digest(decision),
                  previous=previous,origin=origin,origin_sha256=digest(origin),test_only=True)
    except own.Refusal as exc:
        require(exc.status=="STOP" and "бюджет TEST_ONLY" in str(exc),model,t,str(exc))
        status = exc.status
    else:
        raise ValueError((model,t,"changed receipt contract"))
    def compare(doc=origin,limit=own.ZERO_BUDGET):
        return receipt.audit(slot,account,raw,previous,targets,decision,doc,real_limit=limit)
    count = compare()
    if slot["slot"]=="1":
        changed = json.loads(origin)
        changed["begin"]["remaining"] = own.ZERO_BUDGET
        for invalid in (dict(doc=encode(changed)),dict(limit=begin["remaining"])):
            try:
                compare(**invalid)
            except ValueError:
                continue
            raise ValueError("invalid test budget")
    return dict(slot=slot["slot"],path=slot["path"],model=model,signal=t,scope="TEST_ONLY",
                fixed_orders_matched=count,diagnostic="MATCH",
                certificates=report["certificates"],quantities=report["size"],digest_control="MATCH",
                **begin["remaining"],searches=report["searches"],sol1_status=status,reason="NONZERO_SIMULATED_BUDGET",
                begin_sha256=end["begin_sha256"],end_sha256=report["end_sha256"],origin_sha256=digest(origin),
                targets_sha256=digest(targets),previous_end=prior_end or "",authorization="NOT_GRANTED"),digest(current)


def run(out,work):
    n = check_pins()
    b = bridge.Bridge(ROOT)
    pins = pinned.Pins(ROOT)
    terms = source.EventSource(b,pins)
    reader = replay.accepted.market_reader(b,"nominal")
    reference = index(rows(S/"daily.csv"),("model","date"))
    expected = (ROOT/A/"test_only.json").read_bytes()
    attempt_pin = json.loads(expected)["journal"]["attempt_sha256"]
    carried,last,results,steps = {},{},[],[]
    prefix = None
    for stage,t,end in replay.PHASES:
        saved = replay.Packets(pins,stage,t)
        for m in "HBM":
            slot = b.signals["nominal",m,t]
            if t==START:
                state = chain.ledger.initial(m,t,b.mode,"100000",{})
                queue,_ = b.bundle.fixtures.fresh(b.bundle.catalog,m,t,"ARCHIVE")
                pair,pin,_ = bridge.seal_pair(slot,state,queue)
                ref = reference[m,t]
                require(pin.account_sha256==ref["account_sha256"] and pin.queue_sha256==ref["queue_sha256"],m,t)
                account = chain.window.decision_input(state,chain.ledger.measure(state,{}),b.grid.signal_data(t))
                raw,previous = chain.assembly.inventory_bytes(account,slot["forecast_sha256"]),None
            else:
                pair,pin,handoff = carried[m]
                previous,account,raw = handoff.previous,handoff.decision,handoff.inventory
                require(previous["snapshot_sha256"]==json.loads(pair.account)["sha256"] and pin.date==t
                        and previous["inventory_sha256"]==digest(raw)==reference[m,t]["inventory_sha256"],m,t)
            record,prefix = probe(work,slot,account,raw,previous,attempt_pin,last.get(m),prefix)
            results.append(record)
            last[m] = record["end_sha256"]
            # Архивная проверка продолжается только на сохраненных пакетах, отдельно от отказа TEST_ONLY
            files,lock,sealed = saved.open(slot,reader)
            days = [d for d in b.bundle.catalog.sessions[t] if d<=end]
            carried_terms = today = events = fills = 0
            for day in days:
                row = reference[m,day]
                doc,h = terms.document(t,day)
                require(h==row["source_terms_sha256"]==digest(doc),m,day,"terms")
                opened = reader.open_day(sealed,day)
                def quote(requested,sid):
                    require(requested==day,m,day,requested)
                    return opened.quote(sid)
                trade = dict(execution=files,execution_pin=lock) if day==slot["execution"] else {}
                r = rolling.advance_day(b,slot,day,pair,pin,source_terms=doc,source_sha256=h,quote=quote,**trade)
                require(r.committed and r.through==day and r.status=="PASS" and
                        digest(r.snapshots.account)==r.pin.account_sha256==row["account_sha256"] and
                        digest(r.snapshots.queue)==r.pin.queue_sha256==row["queue_sha256"] and
                        r.origin_tape_sha256==row["origin_tape_sha256"] and
                        chain.ledger.text(r.valuation.nav)==row["nav_usd"],m,day,"pair")
                carried_terms += r.carried_terms
                today += r.session_terms
                events += len(r.events)
                fills += len(r.outcomes)
                pair,pin = r.snapshots,r.pin
            carried[m] = pair,pin,r.handoff
            steps.append(dict(model=m,signal=t,through=pin.date,sessions=len(days),events=events,outcomes=fills,
                        term_days=carried_terms,session_terms=today,rights=len(json.loads(pair.account)["rights"]),
                        nav_usd=row["nav_usd"],account_sha256=pin.account_sha256,queue_sha256=pin.queue_sha256,
                        scope="FIXED_PACKET"))
            print(m,t,record["sol1_status"],end,events,flush=True)
    require((work/"state.json").read_bytes()==expected,"journal changed")
    require(len(results)==6 and sum(r["quantities"] for r in results)==106 and
            [sum(r[k] for r in steps) for k in ("sessions","events","outcomes")]==[66,24,64],"coverage")
    june = index(rows(S/"june.csv"),("case",))
    reference = index(rows(Z/"inputs/failures.csv"),("case",))
    require(len(june)==8 and june.keys()==reference.keys(),"June controls")
    for k,item in june.items():
        require(all(item[c]==reference[k][c] for c in item if c in reference[k]),k)
        if k!=("matched",):
            require(item["committed"]=="0" and item["through"]=="2020-06-11"
                    and item["account_before"]==item["account_after"]
                    and item["queue_before"]==item["queue_after"],k,"rollback")
    emit(out/"handoff.csv",results)
    emit(out/"days.csv",steps)
    print("MATCH",n,"inputs, 66 fixed transitions, 6 TEST_ONLY budget stops, 0 searches")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work:
        run(Path(sys.argv[1]),Path(work))
