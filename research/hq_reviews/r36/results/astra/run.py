"""Сборка диагностики R36, эталон открывается после фиксации трех ответов"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r36.results.astra import inputs, test_accept as tests
from research.hq_reviews.r36.results.astra.inputs import (
    JAN, ROOT, R36, digest, encode, evidence, require, source,
)


def control(january, answers, manifests, frozen):
    steps = source.rows(ROOT, source.JANUARY)
    results = []
    for row,(m,(slot, bound, files)) in zip(frozen, january.items(), strict=True):
        archived = evidence.coordinator.ARCHIVE / "decisions" / (m+"_"+JAN) / "targets.csv"
        expected = source.read(ROOT, archived)
        saved = source.unique(steps, m, JAN)
        raw = answers[m]["targets"]
        # В R32 опись доказательств кодировалась без завершающего перевода строки
        file_pins = {name:digest(data) for name,data in files.items()}
        prior_pin = digest(tests.prior.encode(file_pins))
        require(row["slot"] == slot["slot"] and row["model"] == m and row["signal"] == JAN
                and row["packet_lock_sha256"] == digest(bound.packet.lock) == saved["packet_lock_sha256"]
                and bound.inventory_sha256 == saved["ledger_sha256"]
                and row["files_sha256"] == digest(encode(file_pins))
                and prior_pin == saved["evidence_sha256"], "control binding")
        require(raw == expected and digest(raw) == row["targets_sha256"] == saved["targets_sha256"],
                "January byte control")
        for payload in manifests.values():
            require(all(expected not in v and digest(expected).encode() not in v for v in payload.values()),
                    "control present in calculation workspace")
        checked = evidence.counts(slot, bound, raw)
        require(all(v == int(saved[k]) for k,v in checked.items()), "January coverage")
        packet = bound.packet
        lock = json.loads(packet.lock)
        results.append(dict(slot=slot["slot"], path=slot["path"], model=m, signal=JAN,
                            status=answers[m]["status"], scope=row["scope"], authorization=row["authorization"],
                            certificates=len(evidence.proof.CASES), **checked,
                            inventory_sha256=bound.inventory_sha256, packet_lock_sha256=row["packet_lock_sha256"],
                            **{k.split(".")[0]+"_sha256":digest(v) for k,v in sorted(packet.files.items())},
                            order_sha256=digest(encode(lock["ids"])),
                            **{k+"_sha256":v["matrix_sha256"] for k,v in sorted(lock["matrices"].items())},
                            candidate_sha256=digest(files["candidate.json"]) if m != "M" else "",
                            proof_sha256=digest(files["proof.json"]) if m != "M" else "",
                            certificates_sha256=digest(files["certificates.json"]) if m == "M" else "",
                            evidence_sha256=prior_pin, targets_sha256=digest(raw), reference=str(archived), reference_sha256=digest(expected),
                            reference_in_calculation=False, control="BYTE_MATCH", submission="STOP"))
    return results


def readiness(february, refusals):
    result = []
    for slot,bound in february.values():
        job = inputs.february(slot, bound)
        missing, = [r for r in refusals if r["slot"] == slot["slot"] and r["test"] == "MISSING"]
        result.append(dict(**job, path=slot["path"], inventory_sha256=bound.inventory_sha256,
                           forecast_sha256=slot["forecast_sha256"], input_status="PASS",
                           positions=len(evidence.coordinator.kelly.records(bound.packet.files["holdings.csv"])),
                           scope=missing["scope"], status=missing["status"], step=missing["step"],
                           authorization=missing["authorization"], submission="STOP", issued=False))
    return result


def build(out, work):
    inputs.audit()
    january, february = tests.prior.examples(ROOT)
    frozen, answers, manifests = tests.blind(work, january)
    # Сначала записываем хеши всех ответов без обращения к эталонам
    blind = tests.table(frozen)
    (out/"blind.csv").write_bytes(blind)
    require((out/"blind.csv").read_bytes() == blind, "commitment changed")
    checked = control(january, answers, manifests, frozen)
    refusals = tests.refusals(work, january, february)
    pending = readiness(february, refusals)
    require(not list(work.iterdir()), "unexpected files")
    metrics = {k:sum(r[k] for r in checked) for k in ("certificates", "quantities", "strict_holds", "mandatory_exits")}
    require(metrics == dict(certificates=12, quantities=58, strict_holds=8, mandatory_exits=10), "coverage")
    require(len(pending) == 3 and sum(r["positions"] for r in pending) == 59
            and all(r["status"] == "UNKNOWN" for r in pending), "February preparation")
    metrics.update(expected_stops=sum(r["status"] == "STOP" for r in refusals),
                   expected_unknown=sum(r["status"] == "UNKNOWN" for r in refusals),
                   january_tables=len(checked), february_inputs=len(pending), february_quantities_issued=0,
                   attempt_sha256=digest(inputs.read(R36 / "inputs/attempt.json")),
                   control_path=str(source.JANUARY), control_sha256=digest(source.read(ROOT, source.JANUARY)))
    for name,rows in (("certificates", checked), ("readiness", pending), ("refusals", refusals)):
        (out/(name+".csv")).write_bytes(tests.table(rows))
    return metrics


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
    print(report["status"], report.get("reason", ""), report.get("january_tables"), report.get("february_inputs"))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[report["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
