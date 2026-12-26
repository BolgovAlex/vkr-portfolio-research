"""Восстановить решение из сохраненных доказательств, без допуска и вызовов решателя"""
import csv
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r39 import short
from research.hq_reviews.r38.joint import digest, require

DATA = HERE/"attempt"
MODELS = "HBM"
APPROVAL = "80aea8bb1aa80cc4991dd7a728c21eeedc9aed5f"
BEGIN = "79043fa9b962278af4936673d4f80a9d05b6bd73"
REVIEW = "d282d3a836982915125e1d6eb19c2ae677f8860f"


def read(path):
    return json.loads(path.read_bytes())


def audit():
    lock = short.inventory()
    start = read(HERE/"START.json")
    decision = read(HERE/"DECISION.json")
    note = (HERE/"ADMISSION.md").read_bytes()
    budget = dict(calls=3,kelly=8,markowitz=4,retries=0)
    require(note==short.admission(REVIEW,lock) and decision==dict(
        review="PASS",reviewed=REVIEW,review_sha256=digest(note),attempt_id=short.ATTEMPT,
        decision="ONE_DECISION_ONLY",lock_sha256=lock,maximum=budget,
        submission="STOP",annual="NOT_GRANTED"),"decision record")
    require(digest((HERE/"START.json").read_bytes())==
            "1b64639605f90ae63ba89316c5b091336efffe87d55013c4af6614784bda73e2","start bytes")
    require(start==dict(attempt_id=short.ATTEMPT,decision=APPROVAL,lock_sha256=lock,
                        scope="DECISION_ONLY",maximum=budget,submission="STOP",owner=start["owner"])
            and len(bytes.fromhex(start["owner"]))==16,"start record")
    receipt = read(DATA/"receipt.json")
    require(receipt==dict(attempt_id=short.ATTEMPT,decision=APPROVAL,start=BEGIN,lock_sha256=lock,
                         scope="DECISION_ONLY",environment=read(ROOT/short.once.attempt.ENVIRONMENT),
                         submission="STOP",annual="NOT_GRANTED"),"receipt")
    result = read(DATA/"result.json")
    journal = read(DATA/"journal.json")
    require(all(result[key]==value for key,value in receipt.items())
            and journal["attempt_id"]==short.ATTEMPT and journal["scope"]=="PREPARATION_ONLY"
            and journal["authorization"]=="NOT_GRANTED" and journal["submission"]=="STOP"
            and journal["proposed_maximum"]==budget,"separate authorizations")
    return result,journal,budget


def saved(call,row,where):
    model = call.job["model"]
    prefix = "result" if model=="M" else "evidence"
    folder = DATA/model/prefix
    files = {prefix+"/"+p.name:digest(p.read_bytes()) for p in folder.iterdir()}
    require(row["returncode"]==0 and files==row["files_sha256"],"worker output",model)
    for stream in ("stdout","stderr"):
        path = DATA/model/stream
        require(digest(path.read_bytes() if path.exists() else b"")==row[stream+"_sha256"],model,stream)
    batch = short.once.batch
    payload = {name:(folder/name).read_bytes() for name in batch.PAYLOAD[model]}
    signed = {name:digest(payload[name]) for name in batch.PROOFS[model]}
    receipt = dict(job=call.job,status="PASS",scope="PREPARATION_ONLY",files_sha256=signed)
    book = batch.Book(call.slot,call.bound,receipt,payload,None)
    raw = short.proof.derive(call,book,where)
    require(raw==(DATA/"verified"/(model+".csv")).read_bytes(),model,"independent derivation")
    path = folder/"targets.csv"
    require(not path.exists() or path.read_bytes()==raw,model,"process targets")
    return raw


def verify(work):
    result,journal,budget = audit()
    calls = short.prepare_short.checked(work/"packets")
    require(journal["commitments"]=={k:v.commitment for k,v in calls.items()},"packet inputs")
    log = journal["records"]
    expected = [(s,m) for m in MODELS for s in ("RESERVED","RETURNED","VERIFIED")]
    expected += [("FROZEN","")] + [("DIAGNOSED",m) for m in MODELS] + [("FINISH","")]
    require([(r["phase"],r.get("model","")) for r in log]==expected and
            journal["status"]==result["status"]==log[-1]["status"]=="PASS" and
            result["invocations"]==list(MODELS),"record order")
    tables = {}
    seals = {}
    for i,model in enumerate(MODELS):
        call = calls[model]
        reserve,returned,accepted = log[3*i:3*i+3]
        require(reserve["command"]==list(call.description["command"]) and reserve["job"]==call.job
                and reserve["budget_before"]==budget,model,"reservation")
        budget["calls"] -= 1
        budget["markowitz" if model=="M" else "kelly"] -= 4
        require(reserve["budget_after"]==budget,model,"budget")
        raw = saved(call,returned,work/("verify_"+model))
        tables[model] = raw
        seals[model] = dict(lock_sha256=call.job["packet_lock_sha256"],targets_sha256=digest(raw))
        require(all(accepted[k]==v for k,v in seals[model].items())
                and result["reports"][model]==dict(status="PASS",targets_sha256=digest(raw)),model,"targets")
    require(not any(budget.values()) and journal["remaining"]==budget
            and journal["frozen"]==seals,"freeze")
    orders = []
    for model in MODELS:
        diag = short.diagnose(calls[model],tables[model],**seals[model])
        # В JSON кортежи идентификаторов становятся массивами
        require(json.loads(json.dumps(diag,allow_nan=False))==result["diagnostics"][model] and diag["status"]=="PASS"
                and diag["submission"]=="STOP",model,"cash")
        expected_ids = [r["security_id"] for r in csv.DictReader(tables[model].decode().splitlines())]
        require([r["security_id"] for r in diag["rows"]]==expected_ids,model,"target order")
        for r in diag["rows"]:
            orders.append((model,diag["signal"],r["security_id"],str(r["cash_limited_signed"])))
    with (HERE/"inputs/trial.csv").open(newline="") as file:
        keys = [tuple(row[:3]) for row in list(csv.reader(file))[1:]]
    require(len(orders)==len(set(keys))==59 and sorted(r[:3] for r in orders)==sorted(keys),"59 keys")
    with (HERE/"inputs/decision.csv").open(newline="") as file:
        require(list(csv.reader(file))==[["model","signal","security_id","cash_limited_signed"],
                                         *[list(row) for row in orders]],"handoff")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as work:
        verify(Path(work))
    print("MATCH 12 proofs, 59 quantities, 3 cash checks, 0 searches, submission STOP")
