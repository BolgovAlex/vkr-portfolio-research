"""Январская передача байтов и февральский вход без поиска"""
from pathlib import Path
import json
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from research.hq_reviews.r37.bridge import archive
from research.hq_reviews.r38.joint import (
    Q, X, ROOT, JAN, LAST, PILOT, index, rows, require, read_table, text, digest, emit, observe,
)
from research.hq_reviews.r38 import prepare_short
from research.hq_reviews.r38.results.astra import proof
from research.hq_reviews.r38.results.sol_1.funds import diagnose
from research.hq_reviews.r38.results.sol_2 import once, fixtures


Z = X/"r38"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
MODELS = "HBM"


def january(work):
    # Фиксируем ответы, прежде чем читать эталоны и рассчитывать кассу
    calls, verified = {}, {}
    for model in MODELS:
        slot, bound, receipt, payload = archive(model)
        job = receipt["job"]
        files = bound.packet.files
        hashes = {k:digest(v) for k,v in files.items()}
        inventory = {"input/"+k:(len(files[k]),h) for k,h in hashes.items()}
        calls[model] = once.process_call.PreparedCall(
            slot, bound, job, work/("saved_"+model), dict(input_sha256=hashes), inventory, b"")
        book = once.batch.Book(slot,bound,receipt,payload)
        with observe():
            payload = proof.contents(job, slot, bound, book)
            plan = proof.batch.prior._prepare(slot,bound,job,work/model)
            verified[model] = proof.calculate(plan,slot,bound,payload)
    frozen = {model:digest(raw) for model,raw in verified.items()}
    seals = index(rows(A/"archive.csv"),("model",))
    budget = index(rows(Z/"inputs/cash.csv"),("model",))
    result = []
    for model, call in calls.items():
        raw, seal = verified[model], seals[model,]
        require(frozen[model]==seal["targets_sha256"] and raw==(ROOT/PILOT/"decisions"/(model+"_"+JAN)/"targets.csv").read_bytes(),
                model,"certificates")
        data = diagnose(call,raw,lock_sha256=seal["packet_lock_sha256"],targets_sha256=frozen[model])
        n = sum(r["cash_limited_signed"]!=0 for r in data["rows"])
        ref = budget[model,]
        require(data["submission"]=="STOP" and data["status"]=="PASS" and
                len(data["rows"])==int(ref["targets"]) and n==int(ref["orders"]) and
                data["unused_usd"]==ref["unused_usd"],model,"cash")
        result.append(dict(model=model,signal=JAN,targets=len(data["rows"]),nonzero=n,unused=data["unused_usd"],
                           targets_sha256=frozen[model],scope="ARCHIVE_TEST_ONLY",submission="STOP"))
    require(sum(t["targets"] for t in result)==58 and sum(t["nonzero"] for t in result)==34,"January totals")
    return result


def prepared(work):
    calls = prepare_short.checked(work/"packets")
    for model,call in calls.items():
        ref = proof.binding(call)
        plan = proof.clean(call,ref,work/("proof_"+model))
        require(plan["signal"]==LAST and plan["searches"]==0 and plan["positions"]==ref["active"]+ref["exits"],
                model,"input")
        try:
            proof.derive(call,None,work/"missing")
        except ValueError as exc:
            require(getattr(exc,"status",None)=="UNKNOWN",model,"missing evidence")
        else:
            raise ValueError(model,"no evidence")
    attempts = []
    def never(*args,**kwargs):
        attempts.append(True)
        raise AssertionError("unexpected call")
    path = work/"no_launch"
    blocked = once.run_once(calls,None,path,proof.derive,diagnose,never)
    require(not path.exists() and not attempts and not blocked["diagnostics"] and blocked["status"]=="UNKNOWN"
            and blocked["reason"]=="runtime_unattested","preflight",blocked)
    return calls


def synthetic(work):
    for case in (None,"last_proof_refused","interruption"):
        base = work/(case or "ok")
        calls, runtime = fixtures.fixture(base/"calls")
        dest = base/"test"
        result, trace = fixtures.exercise(dest,calls,runtime,case)
        journal = dest/"journal.json"
        old = journal.read_bytes()
        timeline = json.loads(old)
        phases = [t["phase"] for t in timeline["records"]]
        require(timeline["scope"]=="SYNTHETIC" and timeline["submission"]=="STOP","scope")
        if not case:
            require(result["status"]=="PASS" and phases.count("VERIFIED")==3 and phases.count("FROZEN")==1 and
                    max(i for i,s in enumerate(phases) if s=="VERIFIED") < phases.index("FROZEN") < phases.index("DIAGNOSED")
                    and trace["diagnosed"]==list(MODELS),"synthetic sequence")
        else:
            require(result["status"]=="STOP" and not result["diagnostics"] and not timeline["frozen"],case)
            if case=="last_proof_refused":
                require([m for m in MODELS if result["reports"][m]["status"]=="PASS"]==["H","B"],case)
            else:
                require(timeline["remaining"]["kelly"]==0 and phases.count("RESERVED")==2,case)
        repeat, second = fixtures.exercise(dest,calls,runtime)
        require(repeat["reason"]=="repeated_start" and journal.read_bytes()==old and not second["invoked"],"retry")


def run(out):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        summary = january(work)
        synthetic(work)
        prepared(work)
        emit(out/"january.csv",summary)
    print("MATCH 58 January targets, 34 orders, H/B/M prepared, 3 missing proofs, 0 searches")
    print("MATCH synthetic freeze, last refusal, interruption, repeated starts denied")


if __name__=="__main__":
    run(Path(sys.argv[1]))
