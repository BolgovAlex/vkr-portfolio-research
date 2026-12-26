"""Сборка результатов Astra после фиксации шести ответов"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r37.results.astra import inputs, test_batch as tests
from research.hq_reviews.r37.results.astra.inputs import (
    FEB, JAN, R36, R37, ROOT, digest, evidence, read, require,
)
from research.hq_reviews.r36.results.astra.test_accept import table


def control(groups, frozen, answers, manifests):
    # Эталоны и их индивидуальные хеши используются только в этом шаге
    refs = {r["path"]:r["sha256"] for r in inputs.kit(R37/"inputs")}
    rows = []
    for row in frozen:
        key, model, date = row["slot"], row["model"], row["signal"]
        slot, bound = groups[date][model][:2]
        require(key == slot["slot"] and row["packet_lock_sha256"] == digest(bound.packet.lock), "packet binding")
        archive = tests.bridge.PILOT / "decisions" / (model+"_"+date) / "targets.csv"
        raw = answers[key]
        pin = refs[str(archive)]
        require(not (ROOT/archive).is_symlink() and digest(raw) == row["targets_sha256"] == pin
                and raw == (ROOT/archive).read_bytes(), "R25 byte control")
        for payload in manifests.values():
            require(all(raw not in data and pin.encode() not in data for data in payload.values()),
                    "reference in calculation")
        counts = evidence.counts(slot, bound, raw)
        rows.append(dict(slot=key, model=model, signal=date, path=slot["path"], scope=row["scope"],
                         status="PASS", authorization=row["authorization"], submission="STOP",
                         certificates=len(evidence.proof.CASES), **counts, targets_sha256=pin,
                         reference=str(archive), control="BYTE_MATCH", reference_in_calculation=False))
    return rows


def readiness(february, errors):
    result = []
    for model,(slot, bound, job) in february.items():
        failed = [r for r in errors if r["slot"] == slot["slot"]]
        missing, = [r for r in failed if r["test"] == "MISSING"]
        require(job["model"] == model and job["signal"] == FEB and len(failed) == 5
                and all(not r["calculation"] and not r["issued"] for r in failed), "February boundary")
        result.append(dict(**job, positions=len(evidence.coordinator.kelly.records(bound.packet.files["holdings.csv"])),
                           inventory_sha256=bound.inventory_sha256, forecast_sha256=slot["forecast_sha256"],
                           input_status="PASS", scope=missing["scope"], authorization=missing["authorization"],
                           status=missing["status"], step=missing["step"], submission="STOP", issued=False))
    return result


def build(out, work):
    inputs.audit()
    december, january, february = tests.examples()
    frozen, answers, manifests = tests.blind(work, december, january)
    raw = table(frozen)
    (out/"blind.csv").write_bytes(raw)
    require((out/"blind.csv").read_bytes() == raw, "commitment changed")
    checked = control({tests.DEC:december, JAN:january}, frozen, answers, manifests)
    errors = tests.refusals(work, january, february)
    pending = readiness(february, errors)
    require(not list(work.iterdir()) and sum(r["positions"] for r in pending) == 59, "scope")
    summary = {}
    for date in (tests.DEC, JAN):
        rows = [r for r in checked if r["signal"] == date]
        require([r["model"] for r in rows] == list("HBM"), "book order")
        summary[date] = {k:sum(r[k] for r in rows)
                         for k in ("certificates", "quantities", "strict_holds", "mandatory_exits")}
    require(summary[tests.DEC]["quantities"] == 48 and summary[JAN]["quantities"] == 58, "quantity coverage")
    for name,rows in (("certificates", checked), ("readiness", pending), ("refusals", errors)):
        (out/(name+".csv")).write_bytes(table(rows))
    return dict(by_signal=summary, december_local=3, january_interface=3,
                expected_stops=sum(r["status"] == "STOP" for r in errors),
                expected_unknown=sum(r["status"] == "UNKNOWN" for r in errors),
                february_inputs=len(pending), february_calculations=0, february_quantities_issued=0,
                attempt_sha256=digest(read(R36/"inputs/attempt.json")))


def run(root, out):
    out.mkdir()
    report = dict(authorization="NOT_GRANTED", new_solution="UNKNOWN", provenance="UNKNOWN", submission="STOP",
                  fe_progression="STOP", actual_credit="UNKNOWN", cash_available="UNKNOWN", searches=0,
                  new_trades=0, new_decisions=0, annual_paths=0)
    try:
        require(root == ROOT, "repository root")
        with tempfile.TemporaryDirectory() as name:
            metrics = build(out, Path(name))
        report.update(status="PASS", **metrics)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, ArithmeticError, AssertionError) as exc:
        report.update(status=getattr(exc, "status", "STOP"), reason=getattr(exc, "reason", type(exc).__name__))
    report["sha256"] = {p.name:digest(p.read_bytes()) for p in out.glob("*.csv")}
    (out/"result.json").write_text(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False)+"\n",
                                    encoding="utf-8")
    print(report["status"], report.get("reason", ""), report.get("by_signal"))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[report["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
