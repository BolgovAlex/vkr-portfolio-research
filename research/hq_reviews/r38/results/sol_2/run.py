"""Собрать сверку 28.02 и журналы искусственного прохода R38"""

import argparse
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r36.results.sol_2 import attempt
from research.hq_reviews.r37.results.sol_2 import single_pass as batch
from research.hq_reviews.r38.results.sol_2 import fixtures, once


HERE = Path(__file__).resolve().parent
R37_RESULT = Path("research/hq_reviews/r37/results/sol_2/output/result.json")


def verify_inputs(root):
    batch.require(root == attempt.ROOT, "root_outside_loaded_checkout")
    pins = json.loads((HERE / "input_pins.json").read_bytes())
    for name, expected in pins["files"].items():
        path = root / name
        batch.require(path.is_file() and not path.is_symlink() and attempt.digest(path.read_bytes()) == expected,
                      f"input_hash: {name}")
    return pins["revision"]


def real_preparation(root, folder):
    """Штатная граница 28.02. Здесь вызывается только общая подготовка штаба"""
    from research.hq_reviews.r38.prepare_short import checked

    expected = once.short_plan()
    original = (root / attempt.PLAN).read_bytes()
    plan = json.loads(original)
    batch.require(plan["records"] == [] and plan["available_searches"] == 0 and plan["authorization"] == batch.AUTH
                  and attempt.digest(original) == expected["journal_sha256"], "actual_journal_or_budget")
    calls = checked(folder)
    batch.require(tuple(calls) == batch.MODELS and sum(len(call.files) for call in calls.values()) == 39,
                  "prepared_coverage")
    for call, job in zip(calls.values(), expected["jobs"], strict=True):
        batch.require(call.job == {key: job[key] for key in attempt.JOB_KEYS}
                      and call.commitment == job["control"]
                      and call.slot["authorization"] == batch.AUTH, "prepared_job")
        batch.require(not any((call.directory / name).exists() for name in ("result", "evidence", "journal.json")),
                      "unexpected_real_output")
    batch.require((root / attempt.PLAN).read_bytes() == original and not (folder / "journal.json").exists(),
                  "actual_journal_changed")
    return dict(status=batch.AUTH, scope=attempt.SCOPE, authorization=batch.AUTH, submission="STOP", proof="UNKNOWN",
                runtime="UNKNOWN", jobs=len(calls), files=sum(len(call.files) for call in calls.values()),
                variants=sum(len(job["cases"]) for job in expected["jobs"]), real_invokes=0, real_records=0,
                journal_sha256=expected["journal_sha256"], available_searches=0)


def _journal(work):
    return json.loads((work / "journal.json").read_bytes())


def _refusal(name, work, result, trace, state):
    saved = [model for model in batch.MODELS if (work / "verified" / f"{model}.csv").is_file()]
    if state is None:
        batch.require(not work.exists(), "work_created_before_preflight")
        budget = attempt.MAXIMUM
    else:
        batch.require(not state["frozen"], "premature_freeze")
        budget = state["remaining"]
    batch.require(not result["diagnostics"] and not trace["diagnosed"], "partial_diagnostic")
    statuses = {model: entry["status"] for model, entry in result["reports"].items()}
    return dict(test=name, scope=batch.SYNTHETIC, status=result["status"], reason=result["reason"], **statuses,
                invoked=" ".join(trace["invoked"]), verified=" ".join(trace["verified"]), saved=" ".join(saved),
                diagnostics=0, calls_remaining=budget["calls"], kelly_remaining=budget["kelly"],
                markowitz_remaining=budget["markowitz"], retries_remaining=budget["retries"])


def _suite(root):
    folder = root / "complete" / "pass"
    calls, runtime = fixtures.fixture(root / "complete" / "files")
    result, trace = fixtures.exercise(folder, calls, runtime)
    passed = _journal(folder)
    batch.require(result["status"] == "PASS" and all(seq == list(batch.MODELS) for seq in trace.values())
                  and list(passed["frozen"]) == list(batch.MODELS) and passed["remaining"] == dict.fromkeys(attempt.MAXIMUM, 0),
                  "synthetic_complete")
    journals, refusals = {"complete": passed}, []
    for name, (status, reason, called, saved) in fixtures.FAILURES.items():
        folder = root / name / "pass"
        calls, runtime = fixtures.fixture(root / name / "files")
        result, trace = fixtures.exercise(folder, calls, runtime, name)
        state = _journal(folder) if folder.is_dir() else None
        row = _refusal(name, folder, result, trace, state)
        batch.require((row["status"], row["reason"], trace["invoked"], row["saved"].split())
                      == (status, reason, called, saved), "synthetic_refusal")
        refusals.append(row)
        journals[name] = state if state is not None else dict(scope=batch.SYNTHETIC, status=status, reason=reason,
                                                             journal_created=False)
        if name == "interruption":
            before = (folder / "journal.json").read_bytes()
            again, trace = fixtures.exercise(folder, calls, runtime)
            batch.require((again["status"], again["reason"]) == ("STOP", "repeated_start")
                          and not any(trace.values()) and (folder / "journal.json").read_bytes() == before,
                          "repeat_wrote_or_invoked")
            refusals.append(_refusal("repeated_start", folder, again, trace, state))
            journals["repeated_start"] = dict(scope=batch.SYNTHETIC, status="STOP", reason=again["reason"],
                                              unchanged_journal_sha256=attempt.digest(before), recorded_attempt=name)
    return journals, refusals


def _csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(root, output):
    revision = verify_inputs(root)
    work = output.with_name(output.name + "-work")
    work.mkdir(parents=True)
    real = real_preparation(root, work / "february")
    previous = json.loads((root / R37_RESULT).read_bytes())
    batch.require((real["journal_sha256"], real["runtime"], real["proof"], real["status"])
                  == (previous["real_attempt_sha256"], previous["runtime_status"],
                      previous["proof_status"], previous["real_status"]), "prior_boundary")
    journals, refusals = _suite(work / "synthetic")
    batch.require(attempt.digest((root / attempt.PLAN).read_bytes()) == real["journal_sha256"], "actual_journal_changed")
    summary = dict(
        revision=revision, authorization=batch.AUTH, submission="STOP", real_status=real["status"],
        real_scope=real["scope"], real_calls=real["real_invokes"], real_records=real["real_records"],
        real_attempt_sha256=real["journal_sha256"], available_searches=real["available_searches"],
        preparation_jobs=real["jobs"], preparation_files=real["files"], preparation_variants=real["variants"],
        runtime_status=real["runtime"], proof_status=real["proof"], synthetic_status=journals["complete"]["status"],
        synthetic_calls=sum(record["phase"] == "RESERVED" for record in journals["complete"]["records"]),
        synthetic_refusals=len(refusals), real_fe=previous["real_fe"], fe_payment=previous["fe_payment"],
        fe_cash_available=previous["fe_cash_available"], last_close=previous["last_close"],
        trades=0, accounts_advanced=0, annual_risk="NOT_RUN",
    )
    output.mkdir()
    _csv(output / "refusals.csv", refusals)
    _json(output / "result.json", summary)
    _json(output / "synthetic_journals.json", dict(scope=batch.SYNTHETIC, runs=journals))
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
    print(f"PASS: {info['preparation_files']} файлов, {info['synthetic_refusals']} отказов, "
          f"реальный вызов {info['real_status']}")
