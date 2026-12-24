"""Сборка результата R31 без вызовов поиска и торговых модулей"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r31.results.astra import test_attempt
from research.hq_reviews.r31.results.astra.contract import audit, coordinator, digest, encode, require


ATTEMPTS = """case slot path model signal previous_slot scope input_status response_binding
certificate_status certificates provenance_status authorization submission step_status
stage reason exit_code callback_calls last_confirmed_slot last_confirmed_date
interrupted_slot begin_sha256 end_sha256 evidence_sha256 targets_sha256 searches decision_issued test_status""".split()
REPLAY = "slot model signal targets decision_sha256 status search".split()


def observe(name, report, calls):
    result = dict(report, case=name, callback_calls=calls, test_status="PASS")
    return {field: result.get(field, "NOT_RUN" if field=="response_binding" else "") for field in ATTEMPTS}


def build(root, out):
    audit(root)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        inputs = test_attempt.cases(root)
        receipts, snapshot, outputs = test_attempt.accepted(root, work, inputs)
        attempts = [observe("RECORDED", receipt, 1) for receipt in receipts]
        raw = encode(snapshot)
        require(digest(raw) == receipts[-1]["prefix_sha256"], "snapshot", "last commitment")
        (out / "test_only.json").write_bytes(raw)
        failures = test_attempt.negatives(root, work, inputs, outputs)
        attempts.extend(observe(*row) for row in failures)
        (out / "attempts.csv").write_bytes(coordinator.intake.table(attempts, ATTEMPTS))
        replay = test_attempt.replay(root, work, inputs)
        (out / "replay.csv").write_bytes(coordinator.intake.table(replay, REPLAY))
    require(len(receipts) == len(replay) == 6 and sum(r["certificates"] for r in receipts) == 24
            and sum(r["size"] for r in receipts) == sum(int(r["targets"]) for r in replay) == 106
            and all(r["authorization"] == "NOT_GRANTED" and r["submission"] == "STOP"
                    and r["searches"] == 0 and not r["decision_issued"] for r in attempts),
            "coverage", "archive totals or authorization")
    return dict(test_only_steps=len(receipts), expected_refusals=len(failures), replay=len(replay),
                checked_certificates=sum(r["certificates"] for r in receipts),
                matched_quantities=sum(r["size"] for r in receipts))


def run(root, out):
    out.mkdir()
    summary = dict(authorization="NOT_GRANTED", searches=0, new_trades=0, own_decisions=0, annual_paths=0,
                   own_provenance="UNKNOWN", new_convergence="UNKNOWN")
    try:
        summary.update(build(root, out), status="PASS", reason="")
    except (ValueError, KeyError, TypeError, IndexError, AssertionError, OSError) as exc:
        summary.update(status=getattr(exc, "status", "STOP"),
                       reason=exc.strerror if isinstance(exc, OSError) else str(exc))
    summary["sha256"] = {p.name: digest(p.read_bytes()) for p in sorted(out.iterdir())}
    (out / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False)+"\n",
                                     encoding="utf-8")
    print(summary["status"], summary.get("matched_quantities"), summary["reason"])
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[summary["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
