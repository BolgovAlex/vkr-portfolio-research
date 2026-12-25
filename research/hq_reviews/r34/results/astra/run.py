"""Однократная сборка переносимых квитанций R34, без запуска команд решения"""
import csv
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r34.results.astra import pins, preflight as pre, test_preflight
from research.hq_reviews.r34.boundary import prepare

JOB = """slot previous_slot path model signal method mode status step reason positions held active exits scenarios
weight representations nav_usd settled_usd account_sha256 snapshot_sha256 queue_sha256 ledger_sha256
inventory_sha256 bound_sha256 packet_lock_sha256 state_sha256 holdings_sha256 marks_sha256 forecast_sha256
order_sha256 holdings_order_sha256 command_sha256 runtime_status authorization searches proof_status submission""".split()
CASE = """slot model signal interpolation current scenarios active weight matrix_sha256 matrix_file_sha256
order_sha256 command_sha256 status authorization searches""".split()


def table(data, fields):
    return pre.coordinator.intake.table([{k:r.get(k, "") for k in fields} for r in data], fields)


def document(obj):
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)+"\n").encode()


def build(root, work):
    pins.check(root == pins.ROOT, "repository root")
    pins.audit(root)
    inputs, jobs, cases, commands = {}, [], [], {}
    for model in "HBM":
        try:
            slot, handoff, bound = inputs[model] = prepare(model)
            pins.check(handoff.inventory == bound.inventory, "handoff differs from OWN")
        except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error) as exc:
            jobs.append(dict(model=model, signal=pre.SIGNAL, mode="OWN", step="BOUNDARY",
                             status=getattr(exc, "status", "STOP"), authorization="NOT_GRANTED", searches=0,
                             reason=getattr(exc, "reason", type(exc).__name__)))
            continue
        receipt = pre.stage(root, slot, bound, work/model)
        job = dict(slot, **receipt)
        jobs.append(job)
        if receipt["status"] != "PASS":
            continue
        key = slot["slot"]
        commands[key] = receipt["description"]
        job.update(representations=len(receipt["cases"]), runtime_status=commands[key]["runtime_status"])
        for name, sha in receipt["hashes"].items():
            job[name.split(".")[0]+"_sha256"] = sha
        for label in receipt["cases"]:
            interp, current = label.split("/")
            cases.append(dict(job, interpolation=interp, current=current, matrix_sha256=receipt["matrices"][interp],
                              matrix_file_sha256=receipt["matrix_files"][interp]))
    tables = {"jobs.csv":table(jobs, JOB), "cases.csv":table(cases, CASE), "commands.json":document(commands)}
    failures = [r for r in jobs if r["status"] != "PASS"]
    info = dict(jobs=len(commands), cases=len(cases), failures=len(failures))
    if failures:
        info.update(status="STOP" if any(r["status"] == "STOP" for r in failures) else "UNKNOWN",
                    step=failures[0]["step"], reason=failures[0]["reason"])
    else:
        pins.check(len(commands) == 3 and len(cases) == 12 and sum(r["exits"] for r in jobs) == 11,
                   "preparation coverage")
        tests = test_preflight.negatives(root, inputs, work)
        tables["refusals.csv"] = table(tests, list(tests[0]))
        info.update(status="PASS", input_refusals=len(tests), step="PREPARED")
    return tables, info


def run(root, out):
    out.mkdir()
    status = dict(scope="US_DEVELOPMENT", signal=pre.SIGNAL, mode="OWN", authorization="NOT_GRANTED",
                  searches=0, new_trades=0, annual_paths=0, decisions=0, certificates=0, issuance="STOP",
                  solver_environment="UNKNOWN", convergence="UNKNOWN", execution="UNKNOWN",
                  fe_planned="2020-03-01", fe_progression="STOP", actual_credit="UNKNOWN", cash_available="UNKNOWN")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            files, info = build(root, Path(tmp))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error) as exc:
        status.update(status=getattr(exc, "status", "STOP"), step="BUILD",
                      reason=getattr(exc, "reason", type(exc).__name__))
    else:
        for name, raw in files.items():
            (out/name).write_bytes(raw)
        status.update(info, sha256={k:pins.digest(v) for k,v in files.items()})
    (out/"result.json").write_bytes(document(status))
    print(status["status"], status["step"], status.get("reason", ""))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[status["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
