"""Приемка R30 на двух сигналах. Выход каждого шага служит входом следующего"""
import sys
import json
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r30 import joint as prev
from research.hq_reviews.r30.results.astra import proof
from research.hq_reviews.r30.results.sol_1 import packet
from research.hq_reviews.r30.results.terra_a import market
from research.hq_reviews.r30.results.terra_b import session
from research.hq_reviews.r30.results.sol_2 import bridge, replay

require,index,rows,emit,digest = prev.require,prev.index,prev.rows,prev.emit,prev.digest
ledger,inputs,window,assembly = prev.ledger,prev.inputs,prev.window,prev.assembly
START,JAN,FEB = prev.START,prev.JAN,prev.FEB
Z = prev.h.X/"r30"
C,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
KEY = ("model","signal")
EVENT = ("model","date","security_id","type","origin")


def inventory():
    pins = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in pins.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(pins)


def control(actual, expected, key, label):
    def canonical(items):
        return index([{k:str(v) for k,v in r.items()} for r in items],key)
    a,b = canonical(actual),canonical(expected)
    require(a.keys()==b.keys(),label,a.keys()^b.keys())
    for k,r in a.items():
        if r!=b[k]:
            raise ValueError((label,k,{f:(r.get(f),b[k].get(f)) for f in r.keys()|b[k].keys() if r.get(f)!=b[k].get(f)}))


def issue(slot,account,raw,previous,work,reader,receipts,packets):
    m,t = key = slot["model"],slot["signal"]
    doc,book = receipts[key],packets[key]
    h = doc["ledger_sha256"]
    require(digest(raw)==h==book["ledger_sha256"],key,"ledger")
    pin = prev.binding.bind_decision(ROOT,account,raw,h,mode="REPLAY")
    require(pin.inventory_sha256==doc["bound_sha256"]==book["bound_sha256"]
            and digest(pin.packet.lock)==doc["packet_lock_sha256"]==book["packet_lock_sha256"],key,"bound")
    base = ROOT/prev.coordinator.ARCHIVE/"decisions"/f"{m}_{t}"
    a = proof.verify(ROOT,slot,pin,base,work/slot["slot"],mode="REPLAY")
    signed = doc["decision_sha256"]
    require(digest(a["decision"])==a["decision_sha256"]==signed==book["decision_sha256"]
            and digest(a["targets"])==doc["targets_sha256"]==book["targets_sha256"],key,"Astra")
    sent = packet.build(ROOT,slot,account,raw,h,a["targets"],a["decision"],signed,previous=previous)
    submission = digest(sent["submission"])
    require(submission==sent["submission_sha256"]==book["submission_sha256"],key,"Sol 1")
    opened = market.prepare(reader,slot,signed,sent["submission"],book["submission_sha256"],
                            sent["orders"],sent["packets"],sent["holdings"])
    return sent,opened


def execution(slot,sent,opened,book):
    fills = opened.fills()
    require(all(r["path"]==slot["path"] and r["status"] in ("FULL","REJECT") for r in fills),slot["slot"])
    realized = [{k:str(r[k]) for k in window.FILL_FIELDS} for r in fills]
    actual = window.encode_csv(window.FILL_FIELDS,realized)
    # Контрольный хеш взят из отдельной ленты, через границу передаются полученные исходы
    source = prev.h.T/"results/terra_a/output"/("prefix_fills.csv" if slot["signal"]==START else "fills.csv")
    saved = [r for r in rows(source) if all(r[k]==slot[k] for k in KEY)]
    control(realized,saved,window.FILL_FIELDS[:4],"Terra A")
    expected = window.encode_csv(window.FILL_FIELDS,saved)
    files = window.PacketFiles(sent["packets"],sent["orders"],actual)
    pin = bridge.ExecutionPin(slot["path"],slot["slot"],book["orders_sha256"],book["packets_sha256"],digest(expected))
    require(digest(actual)==pin.fills_sha256,slot["slot"],"fill order")
    return files,pin


def terms(model,day):
    # Ровно накопленные к текущей сессии условия. Не передавать сумму из контрольного счета
    items = rows(replay.EVENTS/"archive_full_event_terms.csv")
    applicable = [r for r in items if r["model"]==model and r["type"]==ledger.ENTITLEMENT and r["origin"]<=day]
    return window.encode_csv(assembly.TERM_FIELDS,applicable)


def run(out,work):
    inv = inventory()
    b = bridge.Bridge(ROOT)
    reader = replay.market_reader(b,"nominal")
    receipts,packets = index(rows(C/"receipts.csv"),KEY),index(rows(L/"packets.csv"),KEY)
    require(len(receipts)==len(packets)==6 and receipts.keys()==packets.keys(),"scope")
    daily,events,rates,summary,prior = [],[],[],[],{}
    for t,end in ((START,JAN),(JAN,FEB)):
        for m in "HBM":
            slot = b.signals["nominal",m,t]
            if t==START:
                start = ledger.initial(m,t,b.mode,"100000",{})
                queue,_ = b.bundle.fixtures.fresh(b.bundle.catalog,m,t,"ARCHIVE")
                pair,pin,snapshot = bridge.seal_pair(slot,start,queue)
                opening = ledger.measure(start,{})
                daily.append(replay.daily_receipt(slot,b.mode,opening,None,pin,snapshot,status="OPENING"))
                account = window.decision_input(start,opening,b.grid.signal_data(t))
                raw,previous = assembly.inventory_bytes(account,slot["forecast_sha256"]),None
            else:
                pair,pin,handoff = prior[m]
                previous,account,raw = handoff.previous,handoff.decision,handoff.inventory
                require(previous["slot"]==b.signals["nominal",m,START] and pin.date==t
                        and previous["snapshot_sha256"]==json.loads(pair.account)["sha256"]==packets[m,t]["previous_snapshot_sha256"]
                        and digest(raw)==previous["inventory_sha256"],m,t,"handoff")
            sent,open_day = issue(slot,account,raw,previous,work,reader,receipts,packets)
            days = [d for d in b.bundle.catalog.sessions[t] if d<=end]
            count = 0
            for day in days:
                opened = open_day(day)
                files,claimed = execution(slot,sent,opened,packets[m,t]) if day==slot["execution"] else (None,None)
                origin = terms(m,day)
                def quote(requested,sid):
                    require(requested==day,m,day,requested)
                    return opened.quote(sid)
                r = b.advance_day(slot,day,pair,pin,quote=quote,handle_day=session.step,
                                  origin_tape=origin,origin_sha256=digest(origin),execution=files,execution_pin=claimed)
                require(r.committed and r.status=="PASS" and r.through==day,m,day,r.status,r.through,r.issues)
                require(digest(r.snapshots.account)==r.pin.account_sha256!=pin.account_sha256
                        and digest(r.snapshots.queue)==r.pin.queue_sha256!=pin.queue_sha256,day,m,"pair")
                chk = json.loads(r.snapshots.account)
                daily.append(replay.daily_receipt(slot,b.mode,r.valuation,pin,r.pin,chk["sha256"],
                    document=r.day_sha256,native=r.result_sha256,count=len(r.outcomes),
                    refused=sum(x.shares==0 for x in r.outcomes),events=len(r.events),rights=len(chk["rights"]),
                    handoff=r.handoff.previous["inventory_sha256"] if r.handoff else ""))
                pair,pin = r.snapshots,r.pin
                count += len(r.outcomes)
                events.extend(r.events)
                rates.extend(r.event_terms)
            require(count==int(packets[m,t]["order_count"]) and (r.handoff is not None)==(t==START),m,t,"window")
            prior[m] = pair,pin,r.handoff
            summary.append(dict(slot=slot["slot"],path=slot["path"],model=m,signal=t,through=pin.date,
                         targets=receipts[m,t]["targets"],outcomes=count,sessions=len(days),
                         nav_usd=daily[-1]["nav_usd"],decision_sha256=receipts[m,t]["decision_sha256"],
                         submission_sha256=digest(sent["submission"]),account_sha256=pin.account_sha256,
                         queue_sha256=pin.queue_sha256,origin="REPLAY",search="NOT_RUN"))
            print(m,t,end,count,"OK",flush=True)
    require(len(daily)==69 and len(events)==24 and sum(s["outcomes"] for s in summary)==64
            and sum(int(s["targets"]) for s in summary)==106,"coverage")
    control(daily,rows(S/"daily.csv"),("model","date"),"both snapshots")
    control(events,rows(W/"events.csv"),EVENT,"rights")
    control(rates,rows(W/"event_terms.csv"),EVENT,"terms")
    emit(out/"chain.csv",summary)
    print("MATCH",inv,"inputs, 106 targets, 64 outcomes, 66 paired sessions, 24 events and 69 valuations")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work:
        run(Path(sys.argv[1]),Path(work))
