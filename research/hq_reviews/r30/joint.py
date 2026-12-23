"""Приемка R29. Подготовка задач и повтор сохраненных результатов, без поиска"""
import sys
import tempfile
from pathlib import Path
from functools import lru_cache

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))
from research.hq_reviews.r29 import january, transfer as h
from research.hq_reviews.r29.results.astra import coordinator
from research.hq_reviews.r29.results.sol_1 import binding, submission
from research.hq_reviews.r29.results.sol_2 import consumption
from research.hq_reviews.r29.results.terra_a import access
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r27.results.sol_2 import inputs, window
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

Z = h.X/"r29"
D = Z/"results"
A, L, C, S = [D/r for r in ("terra_a","sol_1","astra","sol_2")]
require, index, rows, digest, emit = h.require,h.index,h.rows,h.digest,h.emit
BOOK, START, JAN, FEB = h.BOOK,h.START,h.JAN,h.FEB
PATH = ("path",*BOOK)


def inventory():
    return {Path(p):r["sha256"] for (p,),r in index(rows(HERE/"inputs/kit.csv"),("path",)).items()}


def calendar():
    slots = index(rows(Z/"inputs/slots.csv"),PATH)
    recorded = index(rows(C/"output/schedule.csv"),PATH)
    require(len(slots)==72 and slots.keys()==recorded.keys(),"schedule")
    for key,slot in slots.items():
        rec = recorded[key]
        require(all(v==rec[k] for k,v in slot.items() if k in rec) and slot["authorization"]=="NOT_GRANTED"
                and rec["schedule_status"]=="PASS" and rec["search"]=="NOT_RUN",key)
    return slots


def early(slots,work):
    reference = index(rows(Z/"inputs/january.csv"),(*BOOK,"change"))
    report = []
    for decision,raw,case in january.cases():
        m,t,change = key = tuple(case[k] for k in (*BOOK,"change"))
        require(case["inventory_sha256"]==reference[key]["inventory_sha256"]==digest(raw), key)
        slot = slots["nominal",m,t]
        folder = work/(m+"_"+change)
        pin = binding.bind_decision(ROOT, decision, raw, reference[key]["inventory_sha256"],mode="OWN")
        job = coordinator.prepare(ROOT,slot,pin,folder,mode="OWN")
        require(job["inventory_sha256"]==digest(raw) and job["searches"]==0 and
                job["positions"]==int(case["positions"]) and len(job["cases"])==4, key, "OWN")
        evidence = ROOT/coordinator.ARCHIVE/"decisions"/f"{m}_{t}"
        try:
            coordinator.verify(ROOT,slot,pin,evidence,folder/"untrusted",mode="OWN")
        except coordinator.Refusal as ex:
            require(ex.status=="STOP" and not (folder/"untrusted").exists(), key, "archive proof")
        else:
            raise ValueError((key,"archive proof accepted in OWN"))
        try:
            binding.bind_decision(ROOT,decision,raw,reference[key]["inventory_sha256"],mode="REPLAY")
            status="PASS"
        except binding.Refusal as ex:
            status=ex.status
        require(status==("PASS" if change=="NONE" else "STOP"),key,"REPLAY")
        report.append(dict(model=m,signal=t,change=change,nav_usd=case["nav_usd"],own_prepare="PASS",
                           replay_bind=status,archive_proof_in_own="STOP",inventory_sha256=digest(raw),
                           packet_lock_sha256=job["packet_lock_sha256"],search="NOT_RUN"))
    require(len(report)==9,"early")
    return report


def reader(pins,path):
    source = index(rows(A/"output/dataset_receipts.csv"),("path",))[path,]
    data = access.prices.build(ROOT,path,trusted_marks_sha256=pins[h.R/"results/sol_1/output/marks.csv"],
                               trusted_closes_sha256=pins[h.R/"results/terra_a/closes.csv"])
    require(digest(data.marks_bytes)==source["marks_sha256"] and digest(data.closes_bytes)==source["closes_sha256"],
            path,"dataset")
    return access.Access(ROOT,data,source["commitment_sha256"],*h.load(pins,Z/"inputs/slots.csv"),
                         *h.load(pins,h.R/"inputs/sessions.csv"),*h.load(pins,h.T/"inputs/conditions.csv"))


def replay(slot,decision,raw,expected,work):
    m,t = key = slot["model"],slot["signal"]
    pin = binding.bind_decision(ROOT,decision,raw,expected,mode="REPLAY")
    out = work/(m+t+"-proof")
    archive = ROOT/coordinator.ARCHIVE/"decisions"/f"{m}_{t}"
    job = coordinator.prepare(ROOT,slot,pin,work/(m+t+"-job"),mode="REPLAY")
    audit = coordinator.verify(ROOT,slot,pin,archive,out,mode="REPLAY")
    targets = (out/"targets.csv").read_bytes()
    receipt = index(rows(C/"output/replay.csv"),BOOK)[key]
    require(digest(targets)==audit["targets_sha256"]==receipt["targets_sha256"]
            and job["ledger_sha256"]==expected and job["searches"]==audit["searches"]==0
            and job["positions"]==audit["targets"] and audit["certificates"]==4,key,"proof")
    sent = submission.submit(ROOT,slot,decision,targets,receipt["targets_sha256"])
    return sent,audit["targets"]


def tape(reader,slot,decision,sent,end):
    m,t = key = slot["model"],slot["signal"]
    path = slot["path"]
    pin = index(rows(A/"packet_pins.csv"),PATH)[path,m,t]
    source = index(rows(A/"sample_pins.csv"),BOOK)[key]
    require(all(pin[k+"_sha256"]==source[k+"_sha256"]==digest(sent[k]) for k in ("orders","packets")),
            key,"pre-price commitments")
    locked = reader.prepare(slot,sent["orders"],pin["orders_sha256"],sent["packets"],pin["packets_sha256"],
                            pin["commitment_sha256"])
    # Для сохраненного примера порядок строк Terra A закреплен отдельно от порядка оптимизатора
    held = index(decision.holdings,("security_id",))
    reference = [r for r in rows(inputs.ARCHIVE/"prefix/holdings.csv") if (r["model"],r["signal"])==key]
    inputs.compare(decision.holdings,reference,h.connect.SEC,("held_shares","mark_usd"),"snapshot")
    ordered = [{f:held[r["security_id"],][f] for f in access.HOLDINGS_FIELDS} for r in reference]
    holdings = window.encode_csv(access.HOLDINGS_FIELDS,ordered)
    @lru_cache(maxsize=1)
    def opened(day):
        require(t<day<=end,"outside prefix",key,day)
        return reader.open_day(locked,day)
    fills = opened(slot["execution"]).fills(holdings,source["holdings_sha256"],source[path+"_holdings_commitment"])
    require(all(row["status"] in ("FULL","REJECT") and row["path"]==path for row in fills),key,"outcomes")
    actual = [{k:str(row[k]) for k in window.FILL_FIELDS} for row in fills]
    previous = h.T/"results/terra_a/output"/("prefix_fills.csv" if t==START else "fills.csv")
    saved = [r for r in rows(previous) if (r["model"],r["signal"])==key]
    inputs.compare(actual,saved,window.FILL_FIELDS[:4],window.FILL_FIELDS[4:],"fixed fills")
    files = window.PacketFiles(sent["packets"],sent["orders"],window.encode_csv(window.FILL_FIELDS,actual))
    return files,lambda day,sid:opened(day).quote(sid),len(fills)


def short(pins,grid,slots,work):
    controls = index(rows(h.Z/"inputs/links.csv"),(*BOOK,"mode"))
    receipts = index(rows(Z/"inputs/transfers.csv"),BOOK)
    accounts = index(rows(Z/"inputs/windows.csv"),(*BOOK,"mode"))
    report = []
    for path in ("nominal","zero"):
        used = reader(pins,path)
        daily,previous = [],{}
        for phase,t,end in (("prefix",START,JAN),("full",JAN,FEB)):
            for m in "HBM":
                slot = slots[path,m,t]
                w = grid.window(t,m,ledger.AFTER)
                control = controls[m,t,w.mode]
                expected = receipts[m,t]["ledger_sha256"]
                if t==START:
                    start = ledger.initial(m,t,w.mode,"100000",{})
                    snap = ledger.snapshot(start)
                    first = ledger.measure(start,{})
                    daily.append(first.row())
                    obj = window.decision_input(start,first,grid.signal_data(t))
                    raw = assembly.inventory_bytes(obj,slot["forecast_sha256"])
                else:
                    snap,p = previous[m]
                    obj,raw = p.decision,p.inventory
                    require(p.snapshot_sha256==control["from_sha256"] and p.inventory_sha256==expected,m,t,"restart")
                require(digest(raw)==expected,m,t,"control input")
                if path=="nominal":
                    sent,count = replay(slot,obj,raw,expected,work)
                else:
                    # Zero проверяет только цены и учет на фиксированных пакетах, решения не переносятся
                    count = 0
                    sent = {}
                    for name,fields in (("orders",window.packets.FIELDS),("packets",window.PACKET_FIELDS)):
                        sample = [r for r in rows(inputs.ARCHIVE/phase/(name+".csv")) if (r["model"],r["signal"])==(m,t)]
                        sent[name] = window.encode_csv(fields,sample)
                files,quote,n = tape(used,slot,obj,sent,end)
                anchors,events,n_events = h.rights(pins,phase,t,end,m)
                nxt = assembly.NextSignal(grid.signal_data(JAN),slots[path,m,JAN]["forecast_sha256"]) if t==START else None
                result = consumption.consume_window(ROOT,slot,w,grid.sessions,snap,files,
                         inputs.trusted(control["from_sha256"],files),quote=quote,event_day=events,
                         origin_tape=anchors,origin_sha256=digest(anchors),through=end,next_signal=nxt)
                require(result.status=="PASS" and not result.issues and
                        result.checkpoint_sha256==control["snapshot_sha256"]==accounts[m,t,w.mode]["snapshot_sha256"]
                        and bool(result.handoff)==bool(nxt),path,m,t,result.status,result.issues)
                previous[m]=result.checkpoint,result.handoff
                daily.extend(v.row() for v in result.daily)
                report.append(dict(path=path,slot=slot["slot"],model=m,signal=t,through=end,
                              role="REPLAY" if count else "FIXED_PACKET",verified_targets=count if count else "",
                              outcomes=n,events=n_events,closes=len(result.daily),nav_usd=ledger.text(result.last_valuation.nav),
                              pending=len(result.checkpoint["queue"]),rights=len(result.checkpoint["rights"]),
                              snapshot_sha256=result.checkpoint_sha256,search="NOT_RUN"))
            inputs.compare(daily,rows(inputs.ARCHIVE/phase/"expected_daily.csv"),("book","date"),
                           ledger.DAILY_FIELDS[2:],"archive "+phase)
        take = [r for r in report if r["path"]==path]
        require(len(daily)==69 and sum(r["outcomes"] for r in take)==64 and sum(r["events"] for r in take)==24,
                path,"coverage")
    require(sum(r["verified_targets"] or 0 for r in report)==106,"counts")
    return report


def run(out):
    pins = inventory()
    for path in pins:
        h.load(pins,path)
    slots = calendar()
    with tempfile.TemporaryDirectory() as work:
        emit(out/"early.csv",early(slots,Path(work)))
        print("MATCH 9 early inputs, 6 changed accounts refused in REPLAY, 0 archived proofs accepted in OWN",flush=True)
        emit(out/"short.csv",short(pins,inputs.grid(ROOT),slots,Path(work)))
        print("MATCH 106 targets, 2 price builds x 64 outcomes, 24 events and 69 valuations, 0 new decisions")


if __name__=="__main__":
    run(Path(sys.argv[1]))
