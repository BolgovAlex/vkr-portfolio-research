"""Сборка трех изолированных папок без запуска поиска и создания попытки"""
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from research.hq_reviews.r38.joint import (
    ROOT, X, AUTH, LAST, rows, index, require, digest, pins, prepare, proof_batch, process_call, allocation,
)

JOURNAL = X/"r36/inputs/attempt.json"
MODELS = "HBM"


def stage(work):
    """Вернуть три PreparedCall и переносимую опись, не смешивая рабочие папки"""
    work = Path(work)
    work.mkdir()
    require(pins() == 929, "input inventory")
    initial = process_call.attempt.read_plan(ROOT)
    require(initial["attempt_id"] == "US_20200228_DECISION_ONLY_01" and initial["records"] == []
            and initial["authorization"] == AUTH and initial["available_searches"] == 0, "initial journal")
    control = index(rows(HERE/"inputs/jobs.csv"), ("model",))
    checkpoints = index(rows(X/"r34/inputs/next.csv"), ("model",))
    cases = index(rows(X/"r34/results/astra/output/cases.csv"), ("model","interpolation","current"))
    require(len(control) == len(checkpoints) == 3 and len(cases) == 12, "control coverage")
    calls, inventory = {}, []
    for model, original in zip(MODELS, initial["jobs"], strict=True):
        check, previous = control[model,], checkpoints[model,]
        slot, handoff, bound = prepare(model)
        job = proof_batch.prior._job(slot, bound)
        require(job == original and job["model"] == model and job["signal"] == LAST
                and job["slot"] == check["slot"] and job["snapshot_sha256"] == previous["snapshot_sha256"]
                and job["command_sha256"] == check["command"] and previous["inventory_sha256"] == bound.inventory_sha256,
                model, "snapshot")
        plan = proof_batch.evidence.coordinator.prepare(ROOT, slot, bound, work/model, mode="OWN")
        call = process_call.bind_prepared(ROOT, work/model, slot, handoff, bound)
        require(Path(plan["cwd"]) == call.directory and call.commitment == check["control"]
                and len(call.files) == int(check["files"]) and call.job == job
                and plan["mode"] == "OWN" and plan["authorization"] == AUTH and plan["searches"] == 0
                and plan["inventory_sha256"] == bound.inventory_sha256 and plan["command"] == call.description["command"]
                and all(plan[k] == job[k] for k in ("slot","model","signal","packet_lock_sha256")),
                model, "process binding")
        require(list(plan["cases"]) == list(proof_batch.evidence.proof.CASES), model, "cases")
        for key in plan["cases"]:
            interpolation, current = key.split("/")
            sample = cases[model,interpolation,current]
            require(sample["matrix_sha256"] == plan["matrices"][interpolation]
                    and sample["command_sha256"] == check["command"] and sample["status"] == "PASS"
                    and sample["authorization"] == AUTH, model, key)
        _, active = allocation.feasibility._verify_bound(slot, bound, job["packet_lock_sha256"])
        require(len(active) == 16 and plan["positions"] == int(check["positions"]), model, "account")
        calls[model] = call
        inventory.append(dict(**job, control=call.commitment, cases=list(plan["cases"]), matrices=plan["matrices"],
                              active=len(active), exits=plan["positions"]-len(active), files=len(call.files)))
    return calls, dict(attempt_id=initial["attempt_id"], journal_sha256=digest((ROOT/JOURNAL).read_bytes()),
                       proposed_maximum=initial["proposed_maximum"], authorization=AUTH, available_searches=0,
                       submission="STOP", jobs=inventory)


def checked(work):
    calls, metadata = stage(work)
    require(metadata == json.loads((HERE/"inputs/short.json").read_bytes()), "preparation changed")
    return calls


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        calls = checked(Path(work)/"packets")
        print("MATCH 3 jobs, 39 files, 12 cases, 48 active and 11 exit rows, NOT_GRANTED, 0 searches")
