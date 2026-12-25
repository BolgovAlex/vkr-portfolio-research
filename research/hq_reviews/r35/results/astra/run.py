"""Сборка диагностики R35 для штаба без сохранения количеств на диске"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r35.results.astra import source, test_evidence as tests
from research.hq_reviews.r35.results.astra.source import digest, require


def build(root, work):
    require(root == source.ROOT, "repository root")
    source.audit(root)
    january, february = tests.examples(root)
    certificates = [tests.positive(root, work, item) for item in january.values()]
    failures = tests.refusals(root, work, january, february)
    require(not list(work.iterdir()), "unexpected workspace output")
    readiness = []
    for model,(slot, bound) in february.items():
        job = source.february(root, slot, bound)
        missing, = [r for r in failures if r["slot"] == slot["slot"] and r["test"] == "NO_PROOF"]
        fields = ("slot", "path", "model", "signal", "positions", "representations", "inventory_sha256",
                  "account_sha256", "snapshot_sha256", "packet_lock_sha256", "forecast_sha256",
                  "order_sha256", "command_sha256", "authorization", "searches", "submission")
        readiness.append(dict({k:job[k] for k in fields}, input_status=job["status"], scope=missing["scope"],
                              status=missing["status"], step=missing["step"], reason=missing["reason"],
                              issued=False))
    metrics = {k:sum(r[k] for r in certificates) for k in ("certificates", "quantities", "strict_holds", "mandatory_exits")}
    require(metrics == dict(certificates=12, quantities=58, strict_holds=8, mandatory_exits=10),
            "January coverage")
    require(len(readiness) == 3 and sum(int(r["positions"]) for r in readiness) == 59
            and all(r["status"] == "UNKNOWN" and r["submission"] == "STOP" for r in readiness),
            "February scope")
    metrics.update(january_tables=len(certificates), february_inputs=len(readiness),
                   expected_stops=sum(r["status"] == "STOP" for r in failures),
                   expected_unknown=sum(r["status"] == "UNKNOWN" for r in failures))
    tables = {"certificates.csv":certificates, "readiness.csv":readiness, "refusals.csv":failures}
    return metrics, {name:source.pre.coordinator.intake.table(data, list(data[0])) for name,data in tables.items()}


def run(root, out):
    out.mkdir()
    status = dict(authorization="NOT_GRANTED", new_solution="UNKNOWN", provenance="UNKNOWN", submission="STOP",
                  fe_progression="STOP", actual_credit="UNKNOWN", cash_available="UNKNOWN", searches=0,
                  new_trades=0, new_decisions=0, annual_paths=0)
    try:
        with tempfile.TemporaryDirectory() as name:
            metrics, files = build(root, Path(name))
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, ArithmeticError, AssertionError) as exc:
        status.update(status=getattr(exc, "status", "STOP"), reason=getattr(exc, "reason", type(exc).__name__))
    else:
        for name, raw in files.items():
            (out/name).write_bytes(raw)
        status.update(status="PASS", **metrics, sha256={k:digest(v) for k,v in files.items()})
    (out/"result.json").write_text(json.dumps(status, sort_keys=True, indent=2, ensure_ascii=False)+"\n",
                                    encoding="utf-8")
    print(status["status"], status.get("reason", ""), status.get("january_tables"), status.get("february_inputs"))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[status["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
