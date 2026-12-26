"""Приемка R36. Проверка передачи доказательств, денег и отказов на трех счетах"""
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r36.cash import (
    ROOT, X, Q, JAN, LAST, PILOT, fixtures, prepare, read_table, index, rows, emit, require, digest, text,
)
from research.hq_reviews.r36.results.astra.accept import accept
from research.hq_reviews.r36.results.astra.test_accept import observe
from research.hq_reviews.r36.results.sol_1.breakdown import breakdown
from research.hq_reviews.r36.results.sol_2 import attempt, cases

Z = X/"r36"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
AUTH = "NOT_GRANTED"


def pins():
    refs = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in refs.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(refs)


def receipt(job,files,scope):
    return dict(job=job,scope=scope,status="PASS",files_sha256={k:digest(v) for k,v in files.items()})


def january(work):
    schedule = index(rows(X/"r29/inputs/slots.csv"),("model","path","signal"))
    saved = {}
    for model in "HBM":
        slot = schedule[model,"nominal",JAN]
        bound = fixtures.samples.packet(ROOT,slot,"OWN")
        files = fixtures.recorded(ROOT,slot)
        job = dict(model=model,signal=JAN,slot=slot["slot"],packet_lock_sha256=digest(bound.packet.lock))
        with observe():
            report = accept(ROOT,slot,bound,receipt(job,files,"ARCHIVE_TEST_ONLY"),files,work)
        require(report["status"]=="PASS" and report["authorization"]==AUTH,model,"January")
        saved[model] = slot,bound,files,report
    return saved


def reconcile(saved):
    # Ответы по всем трем книгам уже получены. Теперь можно сверять с архивом
    previous = index(rows(X/"r32/results/astra/output/steps.csv"),("model","signal"))
    orders = index([r for r in rows(PILOT/"full/orders.csv") if r["signal"]==JAN],("model","security_id"))
    blind = index(rows(A/"blind.csv"),("model",))
    summary = index(rows(L/"summary.csv"),("model",))
    line = index(rows(L/"breakdown.csv"),("model","security_id"))
    cash = index(rows(Z/"inputs/cash.csv"),("model",))
    require(len(line)==58 and len(orders)==34 and len(blind)==len(cash)==len(summary)==3,"January coverage")
    result = []
    for model,(slot,bound,_,report) in saved.items():
        ctrl = previous[model,JAN]
        lock,target = ctrl["packet_lock_sha256"],ctrl["targets_sha256"]
        require(digest(report["targets"])==blind[model,]["targets_sha256"]==target and
                report["targets"]==(ROOT/PILOT/"decisions"/f"{model}_{JAN}"/"targets.csv").read_bytes(),model)
        answer = breakdown(slot,bound,report,lock_sha256=lock,targets_sha256=target)
        require(answer["status"]=="PASS" and answer["authorization"]==AUTH and answer["submission"]=="STOP",model)
        for k in ("targets_sha256","packet_lock_sha256","settled_usd","required_full_cash_usd",
                  "reserve_usd","unused_usd","discarded_buy_usd","surplus_usd","scale"):
            require(answer[k]==summary[model,][k],model,k)
        targets = index(read_table(report["targets"]),("security_id",))
        holdings = index(read_table(bound.packet.files["holdings.csv"]),("security_id",))
        state, = read_table(bound.packet.files["state.csv"])
        raw,units = {},{}
        for (sid,),t in targets.items():
            pos = holdings[sid,]
            raw[sid] = int(t["target_shares"])-int(pos["held_shares"])
            if raw[sid]>0:
                units[sid] = Q(int(105*Q(pos["mark_usd"])),100)*Q(10003,10000)
        full = sum(raw[s]*u for s,u in units.items())
        funds = Q(state["settled_usd"])
        require(0<funds<full==Q(answer["required_full_cash_usd"]),model)
        signed = {s:n*funds//full if n>0 else n for s,n in raw.items()}
        require({s:n for s,n in signed.items() if n}==
                {s:int(r["signed_order"]) for (m,s),r in orders.items() if m==model},model,"orders")
        remaining = funds-sum(signed[s]*u for s,u in units.items())
        require(remaining==Q(cash[model,]["unused_usd"])==Q(answer["unused_usd"])==
                Q(answer["discarded_buy_usd"]) and Q(answer["surplus_usd"])==0,model)
        positive = sum(int(t["target_shares"])>0 for t in targets.values())
        require(positive=={"H":11,"B":8,"M":11}[model],model,"positive target quantities")
        diagnostics = index(answer["rows"],("security_id",))
        require(targets.keys()==holdings.keys()==diagnostics.keys(),model)
        for (s,),r in diagnostics.items():
            ref = line[model,s]
            require(all(("" if v is None else str(v))==ref[k] for k,v in r.items()),model,s,"Sol 1")
            require(signed[s]==r["cash_limited_signed"] and raw[s]==r["raw_signed"],model,s)
            if s in units:
                require(raw[s]>signed[s] and Q(r["unit_with_fee_usd"])==units[s] and
                        Q(r["discarded_buy_usd"])==units[s]*(raw[s]*funds/full-signed[s]) and
                        r["one_more_affordable"]==(units[s]<=remaining),model,s)
        # Стоимость одной дополнительной акции в каждой из семи покупок, без перераспределения
        candidates = sum(u<=remaining for u in units.values())
        require(candidates==int(summary[model,]["one_more_affordable"])==len(units)==7,model)
        result.append(dict(model=model,signal=JAN,targets=len(targets),orders=sum(n!=0 for n in signed.values()),
                           purchases=len(units),unspent_usd=text(remaining),fractional_usd=answer["discarded_buy_usd"],
                           individual_count=candidates,all_seven_usd=text(sum(units.values())),
                           shortfall_usd=text(max(0,sum(units.values())-remaining)),
                           scope="ARCHIVE_TEST_ONLY",submission="STOP"))
    return result


def synthetic():
    runs = json.loads((ROOT/S/"synthetic_journal.json").read_bytes())["runs"]
    demo = runs["complete"]
    require(demo["scope"]=="SYNTHETIC" and demo["authorization"]==AUTH and
            demo["status"]=="PASS" and len(demo["records"])==9 and len(demo["jobs"])==3,"demo")
    left = dict(calls=3,kelly=8,markowitz=4,retries=0)
    for i,job in enumerate(demo["jobs"]):
        model = "HBM"[i]
        left["calls"] -= 1
        left["markowitz" if model=="M" else "kelly"] -= 4
        a,b,c = demo["records"][3*i:3*i+3]
        require(job["model"]==model and job["signal"]=="TEST" and
                all(x["slot"]==job["slot"] for x in (a,b,c)) and
                [x["phase"] for x in (a,b,c)]==["RESERVED","RETURNED","ACCEPTED"] and a["remaining"]==left and
                a["job_sha256"]==digest(attempt.encode(job)) and b["returncode"]==0 and b["matched_job"] and
                demo["receipts"][model]==receipt(job,cases.evidence(job),"SYNTHETIC") and
                b["files_sha256"]==demo["receipts"][model]["files_sha256"],model,"simulation")
    failures = index(rows(S/"refusals.csv"),("test",))
    require(len(failures)==7 and set(runs)=={"complete",*(k for (k,) in failures)},"refusals")
    for (key,),fail in failures.items():
        r = runs[key]
        require(r["status"]==fail["status"]=="STOP" and r["reason"]==fail["reason"] and
                (fail["H"],fail["B"],fail["M"])==("PASS","STOP","UNKNOWN") and "M" not in fail["invoked"],key)
    return demo


def february(saved,work):
    demo = synthetic()
    ref = index(rows(A/"readiness.csv"),("model",))
    original = (ROOT/attempt.PLAN).read_bytes()
    checked = attempt.check(ROOT,work/"prepared")
    require(checked["status"]==checked["authorization"]==AUTH and checked["real_calls"]==0 and
            checked["fe_status"]=="STOP" and checked["submission"]=="STOP" and checked["last_close"]==LAST,
            "real gate",checked["reason"])
    plan = checked["plan"]
    require(plan==json.loads(original) and plan["records"]==[] and plan["available_searches"]==0 and
            len(plan["jobs"])==3 and sum(r["files"] for r in checked["prepared"])==39,"real budget")
    result = []
    for job,prepared in zip(plan["jobs"],checked["prepared"],strict=True):
        m = job["model"]
        slot,_,bound = prepare(m)
        require(all(prepared[k]==v==ref[m,][k] for k,v in job.items()) and
                digest(bound.packet.lock)==job["packet_lock_sha256"] and prepared["calls"]==0,m,"job")
        test_receipt = demo["receipts"][m]
        test_files = cases.evidence(test_receipt["job"])
        stale = saved[m][2]
        probes = [
            ("MISSING",None,{},"UNKNOWN","EVIDENCE"),
            ("JANUARY",receipt(job,stale,"PREPARATION_ONLY"),stale,"STOP","BINDING"),
            ("SYNTHETIC",test_receipt,test_files,"STOP","BINDING"),
            ("RELABELLED_JOB",dict(test_receipt,job=job),test_files,"STOP","AUTHORIZATION"),
        ]
        for label,record,files,status,step in probes:
            report = accept(ROOT,slot,bound,record,files,work/"receive")
            answer = breakdown(slot,bound,report,lock_sha256=job["packet_lock_sha256"],targets_sha256=None)
            require(report["status"]==answer["status"]==status and report["step"]==answer["step"]==step
                    and report["reason"]==answer["reason"] and report["authorization"]==answer["authorization"]==AUTH
                    and "targets" not in report and "rows" not in answer and answer["submission"]=="STOP",m,label,report)
            result.append(dict(model=m,slot=job["slot"],signal=LAST,test=label,step=step,astra=status,sol_1=status,
                               reason=report["reason"],authorization=AUTH,issued=False,submission="STOP"))
    require((ROOT/attempt.PLAN).read_bytes()==original,"attempt changed")
    return result


def run(out):
    with tempfile.TemporaryDirectory() as work:
        saved = january(Path(work))
        frozen = {m:digest(r["targets"]) for m,(_,_,_,r) in saved.items()}
        require(list(frozen)==list("HBM"),"three tables before controls")
        print("FROZEN before archive check",json.dumps(frozen,sort_keys=True),flush=True)
        n = pins()
        cash = reconcile(saved)
        blocked = february(saved,Path(work))
    emit(out/"rounding.csv",cash)
    emit(out/"blocked.csv",blocked)
    print("MATCH",n,"pins, 58 January targets (30 positive), 34 nonzero orders after cash check, 21 buy components, 39 job files, 12 refusals, 0 real calls")


if __name__=="__main__":
    run(Path(sys.argv[1]))
