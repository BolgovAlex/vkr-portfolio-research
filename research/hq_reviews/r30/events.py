"""Адресная передача условий Terra B в учет Sol 2. Только независимые искусственные состояния"""
import sys
from pathlib import Path
from collections import defaultdict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))
from research.hq_reviews.r29 import transfer as h
from research.hq_reviews.r29.results.terra_b import fixtures29, conditions
from research.hq_reviews.r29.results.sol_2 import consumption as consumer
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r27.results.sol_2 import inputs, window
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

D = h.X/"r29/results"
B = D/"terra_b/output"
VRSK, MRK = "CUSIP.92345Y106", "CUSIP.58933Y105"
JUNE = "2020-06-12"
KEY = ("signal","date","security_id")
require, rows, index = h.require,h.rows,h.index


def examples(grid):
    flags, _ = consumer.pinned.source_keys(ROOT,consumer.pinned.manifest())
    expected = index([r for r in rows(B/"resolved.csv") if r["case"] == "ZERO"], KEY)
    by_day = defaultdict(dict)
    for key,source in flags.items():
        by_day[key[:2]]["H",*key] = source
    require(len(expected) == 14 and len(by_day) == 13 and {k[:3] for k in flags} == expected.keys(),"gates")
    for (signal,day), entries in sorted(by_day.items()):
        held = {VRSK:3} if day == JUNE else {}
        call = fixtures29.case(ROOT,signal,day,quantities={day:held})
        slot, result = call["slot"], call["result"]
        previous = max(t for t in grid.sessions.sessions if t < day)
        locks = {(expected[k[1:4]]["queue_sha256"],expected[k[1:4]]["evidence_sha256"]) for k in entries}
        require(len(locks)==1,day,"pins")
        queue, evidence = locks.pop()
        require(queue==call["before"] and evidence==h.digest(call["evidence"]),day,"external pin")
        pin = consumer.EvidencePin(slot["path"],"H",signal,day,previous,queue,evidence)
        yield day, entries, held, call, pin


def isolated(grid, example):
    day, expected, held, call, pin = example
    slot = call["slot"]
    w = grid.window(pin.signal,pin.model,ledger.AFTER)
    resolve = conditions.resolve
    adapter = consumer.EventAdapter(ROOT,slot,w,{day:expected},{day:pin},
                {day:call["evidence"]}.get,resolve,True,lambda t: held if t==day else None)
    feed = adapter.adapt(day,pin.previous_date,call["result"])
    require(index(adapter.log,consumer.KEY).keys() == expected.keys(), day,"keys")
    stops = day=="2020-11-17"
    require(all(r["source_status"]=="STOP" and r["action_status"]==("STOP" if stops else "CONDITIONAL")
                for r in adapter.log),day,adapter.log)
    if stops:
        require(feed.conditions and not call["result"]["checkpoint"], day,"PFE")
    else:
        require(not adapter.failures and not feed.conditions and feed.complete,day,"refused")
    for r in adapter.log:
        yield dict(**{k:r[k] for k in (*consumer.KEY,"source_status","action","action_status","reason")},
                   scope="ISOLATED_SYNTHETIC",before=pin.queue_sha256,evidence_sha256=pin.evidence_sha256)


def june(grid, example, variant):
    day, expected, held, call, pin = example
    require(day==JUNE and len(expected)==2, day)
    w = grid.window(pin.signal,pin.model,ledger.AFTER)
    position = {VRSK:7} if variant=="other_quantity" else dict(held)
    if variant=="held_mrk":
        position[MRK]=1
    snapshot = ledger.snapshot(ledger.initial(w.model,w.signal,w.mode,"100000",position))
    files = inputs.seal_files(w,[],[])
    trust = inputs.trusted(snapshot["sha256"],files)
    def feed(t):
        if t==day:
            return call["result"]
        return assembly.EventDay(w.model,w.signal,t,(),(),(),True)
    def quote(t,sid):
        require(t<=day and sid in position,"synthetic quote")
        return dict(signal=w.signal,date=t,security_id=sid,status="OK",value_usd="10")
    term, = [r for r in rows(h.R/"results/terra_b/final/events.csv") if r["date"]==day
             and r["signal"]==w.signal and r["security_id"]==VRSK]
    anchors = window.encode_csv(assembly.TERM_FIELDS,[dict(model=w.model,date=day,security_id=VRSK,
                    type=ledger.ENTITLEMENT,origin=day,planned=term["scheduled_date"],per_share=term["cash_per_share_usd"])])
    proof = call["evidence"]
    if variant=="wrong_bytes":
        proof += b" "
    result = consumer.consume_window(ROOT,call["slot"],w,grid.sessions,snapshot,files,trust,
                  quote=quote,event_day=feed,origin_tape=anchors,origin_sha256=h.digest(anchors),
                  synthetic=variant!="baseline",resolve=conditions.resolve,
                  evidence_for_day={day:proof}.get,evidence_pins={day:pin},through=day)
    require(len(result.conditions)==2 and all(r["source_status"]=="STOP" for r in result.conditions),variant)
    if variant=="matched":
        require(result.status=="CONDITIONAL" and result.last_valuation.date==day and
                result.last_valuation.rights==ledger.money("0.81") and result.checkpoint
                and all(r["applied"] for r in result.conditions),variant,result.status,result.issues)
    else:
        require(result.status in ("STOP","UNKNOWN") and result.last_valuation.date==pin.previous_date and
                not result.checkpoint and not result.handoff and not any(r["applied"] for r in result.conditions),
                variant,result.status,result.issues)
        reason = {"other_quantity":"amount_does_not_match_pretrade_shares",
                  "held_mrk":"account_pretrade_quantity_not_zero",
                  "wrong_bytes":"evidence_hash_mismatch",
                  "baseline":"source_stop_before_quantity"}[variant]
        require(result.status=="STOP" and reason in {r["reason"] for r in result.issues},variant,"cause")
    return dict(case=variant,model=w.model,signal=w.signal,date=day,vrsk_shares=position[VRSK],
                mrk_shares=position.get(MRK,0),status=result.status,through=result.last_valuation.date,
                applied=sum(r["applied"] for r in result.conditions),rights_at_last_close=ledger.text(result.last_valuation.rights),
                snapshot=int(bool(result.checkpoint)),reasons="|".join(sorted({r["reason"] for r in result.issues})))


def run(out):
    grid=inputs.grid(ROOT)
    data=list(examples(grid))
    decisions=[r for item in data for r in isolated(grid,item)]
    example, = [x for x in data if x[0]==JUNE]
    tests=[june(grid, example, name) for name in ("matched","baseline","wrong_bytes","held_mrk","other_quantity")]
    h.emit(out/"decisions.csv",decisions)
    h.emit(out/"june.csv",tests)
    print("MATCH 13 conditional skips and PFE STOP, 5 June cases")


if __name__=="__main__":
    run(Path(sys.argv[1]))
