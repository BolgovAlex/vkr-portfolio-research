"""Собрать январский контроль, подготовку 28.02 и искусственные отказы R37"""

import argparse
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r36.results.sol_2 import attempt

from research.hq_reviews.r37.results.sol_2 import fixtures, process_call, single_pass as batch


R36 = Path("research/hq_reviews/r36")


def _archive(root, work, reject_last=False):
    from research.hq_reviews.r36.results.astra import accept
    from research.hq_reviews.r36.results.astra.test_accept import observe
    from research.hq_reviews.r36.results.sol_1.breakdown import breakdown

    trace = dict(invoked=[], verified=[], analyzed=[])

    def verify(slot, bound, receipt, payload):
        model = slot["model"]
        trace["verified"].append(model)
        if reject_last and model == "M":
            return dict(model=model, signal=batch.JAN, scope=batch.ARCHIVE, authorization=batch.AUTH,
                        status="STOP", step="CERTIFICATES", reason="archive_last_proof_refused")
        proof = {name: payload[name] for name in receipt["files_sha256"]}
        with observe():
            return accept.accept(root, slot, bound, receipt, proof, work / "math")

    def analyze(slot, bound, report, *, lock_sha256, targets_sha256):
        trace["analyzed"].append(slot["model"])
        return breakdown(slot, bound, report, lock_sha256=lock_sha256, targets_sha256=targets_sha256)

    return batch.replay(root, work, verify, analyze), trace


def _check_archive(root, work, accepted, trace):
    journal = _journal(work)
    batch.require(accepted["status"] == "PASS" and list(journal["frozen"]) == trace["verified"] == trace["analyzed"]
                  == list(batch.MODELS) and not trace["invoked"], "january_pass")
    controls = {r["model"]: r for r in attempt._csv(root, R36 / "results/astra/output/blind.csv")}
    cash = {r["model"]: r for r in attempt._csv(root, R36 / "results/sol_1/output/summary.csv")}
    rows = []
    for model in batch.MODELS:
        report = accepted["reports"][model]
        diag = accepted["diagnostics"][model]
        seal = journal["frozen"][model]
        raw = (work / "verified" / f"{model}.csv").read_bytes()
        files = next(row["payload_sha256"] for row in journal["records"]
                     if row["phase"] == "RECEIVED" and row["model"] == model)
        target_count = len(diag["rows"])
        nonzero = sum(row["cash_limited_signed"] != 0 for row in diag["rows"])
        money = {key: diag[key] for key in ("settled_usd", "reserve_usd", "unused_usd", "discarded_buy_usd")}
        batch.require(raw == report["targets"] and attempt.digest(raw) == controls[model]["targets_sha256"]
                      == seal["targets_sha256"] and seal["lock_sha256"] == controls[model]["packet_lock_sha256"]
                      and len(raw) == int(controls[model]["size"]) and target_count == int(cash[model]["targets"])
                      and nonzero == int(cash[model]["nonzero"])
                      and all(value == cash[model][key] for key, value in money.items()), "january_reference")
        rows.append(dict(model=model, signal=batch.JAN, slot=diag["slot"], scope=batch.ARCHIVE, status="PASS",
                         authorization=batch.AUTH, submission="STOP", packet_lock_sha256=seal["lock_sha256"],
                         targets_sha256=seal["targets_sha256"], payload_files=len(files),
                         target_rows=target_count, diagnostic_rows=target_count, archived_nonzero_rows=nonzero,
                         archive_match=1, **money))
    return rows, journal


def _journal(work):
    return json.loads((work / "journal.json").read_bytes())


def _refusal(name, result, trace, work):
    journal = _journal(work)
    reports = result["reports"]
    kept = [model for model in batch.MODELS if (work / "verified" / f"{model}.csv").is_file()]
    batch.require(not result["diagnostics"] and not trace["analyzed"] and not journal["frozen"], "partial_diagnostic")
    return dict(test=name, scope=result["scope"], status=result["status"], step=result["step"],
                reason=result["reason"], H=reports["H"]["status"], B=reports["B"]["status"], M=reports["M"]["status"],
                invoked=" ".join(trace["invoked"]), verified=" ".join(trace["verified"]), saved=" ".join(kept),
                diagnostics=len(result["diagnostics"]), authorization=batch.AUTH, submission="STOP"), journal


def _synthetic_suite(work):
    prepared, runtime = fixtures.fixture(work / "complete" / "files")
    result, trace = fixtures.exercise(work / "complete" / "pass", prepared, runtime)
    complete = _journal(work / "complete" / "pass")
    batch.require(result["status"] == "PASS" and all(books == list(batch.MODELS) for books in trace.values())
                  and complete["remaining"] == dict.fromkeys(attempt.MAXIMUM, 0), "synthetic_pass")
    journals, rows = {"complete": complete}, []
    for name, (status, reason, failed) in fixtures.FAILURES.items():
        folder = work / name / "pass"
        prepared, runtime = fixtures.fixture(work / name / "files")
        result, trace = fixtures.exercise(folder, prepared, runtime, name)
        row, state = _refusal(name, result, trace, folder)
        before = list(batch.MODELS[:batch.MODELS.index(failed)])
        batch.require((result["status"], result["reason"]) == (status, reason)
                      and row["saved"].split() == before and not any(
                          model in trace["invoked"] for model in batch.MODELS[batch.MODELS.index(failed) + 1:]),
                      "unexpected_synthetic_result")
        journals[name] = state
        rows.append(row)
        if name == "interruption":
            raw = (folder / "journal.json").read_bytes()
            again, trace = fixtures.exercise(folder, prepared, runtime)
            batch.require((again["status"], again["reason"]) == ("STOP", "repeated_start")
                          and not any(trace.values()) and (folder / "journal.json").read_bytes() == raw,
                          "repeat_wrote_or_invoked")
            repeated, _ = _refusal("repeated_start", again, trace, folder)
            rows.append(repeated)
            journals["repeated_start"] = dict(status="STOP", reason=again["reason"], scope=batch.SYNTHETIC,
                                             journal_sha256=attempt.digest(raw), unchanged=True)
    return rows, journals


def _csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(root, output):
    batch.check_inputs(root)
    work = output.with_name(output.name + "-work")
    work.mkdir(parents=True)
    real = batch.prepare(root, work / "preparation")
    batch.require(real["status"] == batch.AUTH and real["real_calls"] == 0 and not real["plan"]["records"],
                  "real_attempt_not_closed")

    from research.hq_reviews.r34.boundary import prepare
    for model, job in zip(batch.MODELS, real["plan"]["jobs"], strict=True):
        slot, handoff, bound = prepare(model)
        check = process_call.bind_prepared(root, work / "preparation" / model, slot, handoff, bound)
        batch.require(check.job == job, "real_prepared_call_binding")

    normal = work / "january"
    result, trace = _archive(root, normal)
    january, january_journal = _check_archive(root, normal, result, trace)
    rejected = work / "january_last_refused"
    failure, trace = _archive(root, rejected, reject_last=True)
    row, failure_journal = _refusal("january_last_proof_refused", failure, trace, rejected)
    batch.require((row["status"], row["reason"], row["saved"]) == ("STOP", "archive_last_proof_refused", "H B")
                  and all((rejected / "verified" / f"{model}.csv").read_bytes()
                          == (normal / "verified" / f"{model}.csv").read_bytes() for model in ("H", "B")),
                  "january_refusal_prefix")
    refusals, synthetic = _synthetic_suite(work / "synthetic")
    real_digest = attempt.digest((root / attempt.PLAN).read_bytes())
    previous = json.loads((root / R36 / "results/sol_2/output/result.json").read_bytes())
    batch.require(real_digest == previous["real_attempt_sha256"] == batch.pins()["files"][str(attempt.PLAN)]
                  and (real["fe_status"], real["runtime_status"], real["last_close"])
                  == (previous["real_fe"], previous["runtime_status"], previous["last_close"]),
                  "actual_journal_or_boundary_changed")
    summary = dict(
        revision=batch.pins()["revision"], authorization=batch.AUTH, submission="STOP",
        january_status=result["status"], january_books=len(january),
        january_targets=sum(row["target_rows"] for row in january), archive_match=True,
        frozen_before_diagnostics=True, refusals=len(refusals) + 1,
        synthetic_status=synthetic["complete"]["status"], real_status=real["status"],
        real_records=0, real_calls=0, available_searches=0, preparation_files=sum(row["files"] for row in real["prepared"]),
        runtime_status=real["runtime_status"], environment_requirements=real["environment_requirements"],
        proof_status=real["proof_status"], real_attempt_sha256=real_digest,
        real_fe=real["fe_status"], fe_payment=real["fe_payment"], fe_cash_available=real["fe_cash_available"],
        last_close=real["last_close"], trades=0, accounts_advanced=0, annual_risk="NOT_RUN",
    )
    output.mkdir()
    _csv(output / "january.csv", january)
    _csv(output / "refusals.csv", [row, *refusals])
    _json(output / "journals.json", dict(january=january_journal, january_last_refused=failure_journal,
                                        synthetic=synthetic))
    _json(output / "result.json", summary)
    (output / "output.sha256").write_text(
        "".join(f"{attempt.digest(path.read_bytes())}  {path.name}\n" for path in sorted(output.iterdir())),
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    info = run(args.root.resolve(), args.output.resolve())
    print(f"PASS: {info['january_targets']} январских целей, {info['refusals']} отказов, "
          f"реальный вызов {info['real_status']}")
