"""Прямая передача четырех документов для диагностики. Никаких документов для торгов"""
from fractions import Fraction
from pathlib import Path
import json
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r32.results.astra import producer
from research.hq_reviews.r32.results.sol_1 import consumer
from research.hq_reviews.r32.results.sol_2 import day
from research.hq_reviews.r32.results.terra_b import terms
from research.hq_reviews.r32 import source_days
from research.hq_reviews.r31.results.astra import fixtures
from research.hq_reviews.r31.results.astra.contract import encode,coordinator
from research.hq_reviews.r31.results.sol_2 import pinned,replay
from research.hq_reviews.r30.results.sol_2 import bridge
from research.hq_reviews.r31 import chain

X = Path("research/hq_reviews")
Z = X/"r32"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
rows,emit,index,digest,require = chain.rows,chain.emit,chain.index,chain.digest,chain.require
START,JAN,FEB = chain.START,chain.JAN,chain.FEB
text = chain.ledger.text
LIMIT = dict(decisions=0,kelly=0,markowitz=0)


def pins():
    refs = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in refs.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(refs)


def compare(slot, delivery, diag):
    """Только после получения результата можно открыть эталон количеств и подач"""
    n = slot["slot"]
    a = index(rows(A/"steps.csv"),("slot",))[n,]
    c = index(rows(L/"receipts.csv"),("slot",))[n,]
    old = index(rows(Z/"inputs/handoff.csv"),("slot",))[n,]
    require(set(diag)=={"scope","authorization","cash","rows"} and diag["scope"]=="TEST_ONLY"
            and diag["authorization"]=="NOT_GRANTED" and old["sol1_status"]=="STOP",n,"scope")
    require(set(delivery)=={"prefix","decision","origin","targets"},n)
    for name,value in delivery.items():
        field = name+"_sha256"
        require(a[field]==c[field]==digest(value),n,name)
    journal = json.loads(delivery["prefix"])
    result = journal["results"][-1]
    require(result["certificates"]==4 and result["step_status"]=="PASS" and
            result["submission"]=="STOP" and not result["decision_issued"] and result["searches"]==0 and
            result["provenance_status"]=="UNKNOWN" and result["end_sha256"]==old["end_sha256"],n)
    m,t = slot["model"],slot["signal"]
    base = X/"r25/pilot/nominal"
    require((ROOT/base/"decisions"/f"{m}_{t}"/"targets.csv").read_bytes()==delivery["targets"],n,"quantities")
    control = index([r for r in rows(base/"full/orders.csv") if (r["model"],r["signal"])==(m,t)],("security_id",))
    detail = index(diag["rows"],("security_id",))
    live = {k:r for k,r in detail.items() if r["cash_limited"]}
    require(len(detail)==result["size"]==int(c["quantities"]) and live.keys()==control.keys(),n,"orders")
    for k,r in control.items():
        require(live[k]["cash_limited"]==int(r["signed_order"])
                and live[k]["limit_cents"]==100*Fraction(r["order_limit_usd"]),n,k)
    cash = {k:Fraction(v) for k,v in diag["cash"].items()}
    reserve = sum(Fraction(r["order_limit_usd"])*max(0,int(r["signed_order"])) for r in control.values())*Fraction(10003,10000)
    require(reserve==cash["after_reserve_usd"]==Fraction(c["reserve_after_usd"])
            and cash["before_reserve_usd"]==Fraction(c["reserve_before_usd"])
            and cash["settled_usd"]==Fraction(c["settled_usd"])
            and cash["settled_usd"]-reserve==cash["free_after_reserve_usd"]==Fraction(c["free_after_reserve_usd"])>=0,n)
    return dict(slot=n,model=m,signal=t,certificates=4,quantities=len(detail),nonzero=len(live),
                cash_usd=text(cash["settled_usd"]),reserve_usd=text(reserve),
                free_after_usd=text(cash["settled_usd"]-reserve),origin_sha256=digest(delivery["origin"]),
                end_sha256=result["end_sha256"],prefix_sha256=digest(delivery["prefix"]),
                r31=old["sol1_status"],diagnostic="PASS",scope=diag["scope"],authorization=diag["authorization"],
                provenance=result["provenance_status"],submission=result["submission"])


def handoff(work,slot,account,raw,previous,before,end):
    n = slot["slot"]
    seal = index(rows(Z/"prefixes.csv"),("slot",))[n,]
    require((seal["before_sha256"] or None)==before,n,"prior prefix")
    bound = chain.prev.binding.bind_decision(ROOT,account,raw,digest(raw),mode="OWN")
    proofs = fixtures.recorded(ROOT,slot)
    anchor = seal["previous_document_sha256"] or None
    opts = dict(previous_document_sha256=anchor,real_limit=LIMIT.copy())
    delivery = producer.simulate(ROOT,slot,bound,work,previous=previous,previous_sha256=end,
                     attempt_sha256=producer.pins.SPEC["attempt_sha256"],prefix_sha256=before,
                     environment=coordinator.environment(ROOT),runner=lambda req: fixtures.reply(req,proofs),**opts)
    require((work/"state.json").read_bytes()==delivery["prefix"] and
            digest(delivery["prefix"])==seal["after_sha256"],n,"prefix")
    def receive(document,prev):
        return consumer.receive(ROOT,slot,account,raw,digest(raw),document,previous=prev,
                       previous_document_sha256=anchor,prefix_sha256=seal["after_sha256"],real_limit=LIMIT.copy())
    diag = receive(delivery,previous)
    if previous:
        altered = dict(previous,snapshot_sha256="0"*64)
        origin = json.loads(delivery["origin"])
        origin["previous"]["snapshot_sha256"] = altered["snapshot_sha256"]
        try:
            receive(dict(delivery,origin=encode(origin)),altered)
        except consumer.Refusal as exc:
            require(exc.status=="STOP" and "снимка" in str(exc),n,"previous",str(exc))
        else:
            raise ValueError("unbound snapshot")
    return compare(slot,delivery,diag)


def session(b,slot,pair,pin,today,raw,calls,quote,trade):
    key = slot["signal"],today
    sha = index(rows(Z/"source_days.csv"),("signal","date"))[key]["source_sha256"]
    def supply(s,d,src,h):
        require((s,d,src,h)==(slot,today,raw,sha),key,"unexpected input")
        calls.append(d)
        return terms.provide(s,d,src,h)
    def advance(doc,provider):
        return day.advance(b,slot,today,pair,pin,source_day=doc,source_sha256=sha,provider=provider,
                           quote=quote,**trade)
    if slot["model"]=="H" and today in ("2020-01-02",FEB):
        def wrong(s,d,src,h):
            response = terms.provide(s,d,src,h)
            edited = json.loads(response["terms"])
            edited["terms"][0]["per_share"] = "999"
            return dict(response,terms=encode(edited))
        failed = advance(None,supply) if today==FEB else advance(raw,wrong)
        want = "missing_source_document" if today==FEB else "provider_term_values_mismatch"
        require(failed.status==("UNKNOWN" if today==FEB else "STOP") and not failed.committed
                and failed.pin==pin and failed.snapshots==pair and failed.through==pin.date
                and failed.handoff is None and any(i["reason"]==want for i in failed.issues),key,failed.issues)
    count = len(calls)
    r = advance(raw,supply)
    require(len(calls)==count+1 and r.status=="PASS" and r.committed and r.through==today,key,r.issues)
    return r


def run(out,work):
    count = pins()
    b = bridge.Bridge(ROOT)
    reader = replay.accepted.market_reader(b,"nominal")
    observed = index(rows(S/"days.csv"),("model","date"))
    documents = iter(source_days.prepare())
    short = [r for r in rows(Z/"source_days.csv") if r["example"]=="SHORT"]
    staged = work/"source"
    staged.mkdir()
    folder = work/"attempt"
    carried,last,results,steps,calls = {},{},[],[],[]
    prefix = None
    for stage,t,end in replay.PHASES:
        # Помещаем на вход только документы текущего окна
        for expected in [r for r in short if r["signal"]==t]:
            actual,packet = next(documents)
            require(actual["source_sha256"]==expected["source_sha256"]==digest(packet)
                    and expected["date"]==actual["date"],t,expected["date"])
            (staged/actual["date"]).write_bytes(packet)
        saved = replay.Packets(pinned.Pins(ROOT),stage,t)
        days = [d for d in b.bundle.catalog.sessions[t] if d<=end]
        for m in "HBM":
            slot = b.signals["nominal",m,t]
            if t==START:
                state = chain.ledger.initial(m,t,b.mode,"100000",{})
                queue,_ = b.bundle.fixtures.fresh(b.bundle.catalog,m,t,"ARCHIVE")
                pair,pin,_ = bridge.seal_pair(slot,state,queue)
                ref = observed[m,t]
                require(pin.account_sha256==ref["account_sha256"] and pin.queue_sha256==ref["queue_sha256"],m,t)
                account = chain.window.decision_input(state,chain.ledger.measure(state,{}),b.grid.signal_data(t))
                raw,previous = chain.assembly.inventory_bytes(account,slot["forecast_sha256"]),None
            else:
                pair,pin,link = carried[m]
                previous,account,raw = link.previous,link.decision,link.inventory
                require(previous["snapshot_sha256"]==json.loads(pair.account)["sha256"] and pin.date==t
                        and previous["inventory_sha256"]==digest(raw)==observed[m,t]["inventory_sha256"],m,t)
            record = handoff(folder,slot,account,raw,previous,prefix,last.get(m))
            results.append(record)
            last[m],prefix = record["end_sha256"],record["prefix_sha256"]
            # Для учета используем только исходные зафиксированные пакеты
            files,lock,sealed = saved.open(slot,reader)
            events = outcomes = 0
            for date in days:
                row = observed[m,date]
                opened = reader.open_day(sealed,date)
                def quote(requested,sid):
                    require(requested==date,m,date,requested)
                    return opened.quote(sid)
                trade = dict(execution=files,execution_pin=lock) if date==slot["execution"] else {}
                packet = (staged/date).read_bytes()
                r = session(b,slot,pair,pin,date,packet,calls,quote,trade)
                require(digest(r.snapshots.account)==r.pin.account_sha256==row["account_sha256"]
                        and digest(r.snapshots.queue)==r.pin.queue_sha256==row["queue_sha256"]
                        and r.origin_tape_sha256==row["origin_tape_sha256"] and digest(packet)==row["source_day_sha256"]
                        and text(r.valuation.nav)==row["nav_usd"] and len(r.outcomes)==int(row["outcomes"])
                        and len(r.events)==int(row["events"]),m,date,"settlement")
                events += len(r.events)
                outcomes += len(r.outcomes)
                pair,pin = r.snapshots,r.pin
            if end==FEB:
                # Только последняя подтвержденная пара, без продолжения пути
                (out/f"{m}.account.json").write_bytes(pair.account)
                (out/f"{m}.queue.json").write_bytes(pair.queue)
            carried[m] = pair,pin,r.handoff
            steps.append(dict(slot=slot["slot"],model=m,signal=t,through=pin.date,sessions=len(days),
                      outcomes=outcomes,events=events,rights=len(json.loads(pair.account)["rights"]),nav_usd=row["nav_usd"],
                      account_sha256=pin.account_sha256,queue_sha256=pin.queue_sha256,scope="FIXED_PACKET"))
            print(m,t,"DIRECT",record["diagnostic"],record["quantities"],events,pin.date,flush=True)
        if end==JAN:
            require(len(calls)==63 and max(calls)==JAN and not (staged/FEB).exists(),"future")
    require(len(results)==6 and [sum(x[k] for x in results) for k in ("certificates","quantities","nonzero")]==[24,106,64]
            and len(calls)==66 and len(observed)==69 and
            [sum(x[k] for x in steps) for k in ("sessions","events","outcomes")]==[66,24,64],"coverage")
    emit(out/"direct.csv",results)
    emit(out/"balances.csv",steps)
    print("MATCH",count,"inputs, 6 direct handoffs, 66 daily calls, 3 rejected snapshots and 2 rollbacks")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work:
        run(Path(sys.argv[1]),Path(work))
