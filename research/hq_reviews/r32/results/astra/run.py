"""Одна сборка диагностики R32 Astra из корня репозитория"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r32.results.astra import pins, test_producer
from research.hq_reviews.r31.results.astra.contract import coordinator, digest, require


def build(root):
    require(root == pins.ROOT, "root", "run from the checked repository")
    pins.audit(root)
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        steps = test_producer.accepted(root, work)
        refusals = test_producer.refusals(root, work)
    metrics = {k:sum(r[k] for r in steps) for k in ("certificates", "quantities", "strict_holds", "mandatory_exits")}
    require(len(steps) == 6 and metrics["certificates"] == 24 and metrics["quantities"] == 106
            and metrics["strict_holds"] > 0 and metrics["mandatory_exits"] > 0,
            "six", "coverage")
    metrics.update(steps=len(steps), expected_refusals=len(refusals),
                   r31_sol1_stops=sum(r["r31_sol1_status"] == "STOP" for r in steps))
    return metrics, {"steps.csv":steps, "refusals.csv":refusals}


def run(root, out):
    out.mkdir()
    result = dict(scope="TEST_ONLY", authorization="NOT_GRANTED", searches=0, new_trades=0,
                  annual_paths=0, decision_issued=False, provenance_status="UNKNOWN", submission="STOP",
                  new_convergence="UNKNOWN", attempt_sha256=pins.SPEC["attempt_sha256"])
    try:
        metrics, tables = build(root)
        for name, rows in tables.items():
            (out / name).write_bytes(coordinator.intake.table(rows, list(rows[0])))
        result.update(status="PASS", **metrics)
    except (ValueError, KeyError, TypeError, IndexError, AssertionError, OSError) as exc:
        result.update(status=getattr(exc, "status", "STOP"), reason=getattr(exc, "reason", type(exc).__name__))
    result["sha256"] = {p.name: digest(p.read_bytes()) for p in sorted(out.iterdir())}
    (out / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False)+"\n",
                                     encoding="utf-8")
    print(result["status"], result.get("reason", ""), result.get("quantities", 0))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[result["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
