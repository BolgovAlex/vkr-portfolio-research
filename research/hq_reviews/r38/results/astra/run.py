"""Итог Astra R38 по трем задачам и восьми вариантам исходных долей"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r38.results.astra import fee, inputs, test_proof, test_fee
from research.hq_reviews.r38.results.astra.inputs import ROOT, digest, read, require
from research.hq_reviews.r36.results.astra.test_accept import table


def build(out, work):
    calls = inputs.checked(work/"prepared")
    failures = []
    prepared, folders = test_proof.prepare(calls, work/"verification", failures)
    require(list(calls) == list("HBM") and sum(row["files"] for row in prepared) == 39
            and sum(row["positions"] for row in prepared) == 59, "February coverage")
    records, answers = test_proof.january(work, failures)
    frozen = table(records)
    (out/"archive.csv").write_bytes(frozen)
    require((out/"archive.csv").read_bytes() == frozen and sum(r["quantities"] for r in records) == 58,
            "January coverage")
    for row in records:
        label = row["model"]+"_"+row["signal"]
        reference = test_proof.bridge.PILOT / "decisions" / label / "targets.csv"
        require(answers[row["model"]] == read(reference), "January byte control "+label)
    require(len({(r["model"],r["signal"],r["test"]) for r in failures}) == len(failures), "duplicate refusal")

    test_fee.boundaries()
    estimates, limits, scenarios = [], [], []
    for model in "HB":
        rows, checks, multipliers = fee.analyze(calls[model])
        test_fee.compare(calls[model], folders[model], rows, checks, multipliers)
        estimates.extend(rows)
        limits.extend(checks)
        scenarios.extend(multipliers)
    keys = [(r["model"], r["interpolation"], r["current"], r["scenario"]) for r in scenarios]
    require(len(set(keys)) == len(keys) == 480, "scenario keys")
    for name,rows in (("prepared",prepared), ("refusals",failures), ("summary",estimates),
                      ("feasibility",limits), ("scenarios",scenarios)):
        (out/(name+".csv")).write_bytes(table(rows))
    return dict(prepared_books=len(calls), january_tables=len(records), january_control="BYTE_MATCH",
                representations=len(estimates), equal_weight_scenarios=60, scenario_rows=len(scenarios),
                feasible=sum(r["feasible"] for r in limits),
                expected_unknown=sum(r["status"] == "UNKNOWN" for r in failures),
                expected_stops=sum(r["status"] == "STOP" for r in failures),
                short_sha256=digest(read(inputs.R38/"inputs/short.json")),
                journal_sha256=inputs.short()["journal_sha256"])


def run(root, out):
    out.mkdir()
    report = dict(authorization="NOT_GRANTED", new_solution="UNKNOWN", provenance="UNKNOWN", submission="STOP",
                  fe_progression="STOP", actual_credit="UNKNOWN", cash_available="UNKNOWN", searches=0,
                  new_trades=0, new_decisions=0, annual_paths=0, february_quantities_issued=0)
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
    print(report["status"], report.get("reason", ""), report.get("scenario_rows"), report.get("feasible"))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[report["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
