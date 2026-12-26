"""Собрать сверку подготовки R36 и журнал изолированных имитаций"""

import argparse
import csv
import json
from pathlib import Path
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r36.results.sol_2 import attempt, cases, simulation


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _refusal_row(name, reason, stopped, calls, checked):
    status = {model: entry["status"] for model, entry in stopped["outcomes"].items()}
    reserved = sum(row["phase"] == "RESERVED" for row in stopped["records"])
    exit_codes = [row["returncode"] for row in stopped["records"]
                  if row["phase"] == "RETURNED" and row["slot"] == "8"]
    return dict(test=name, status="STOP", reason=reason, scope=simulation.SCOPE, authorization=attempt.AUTH,
                invoked="".join(calls), verified="".join(checked), H=status["H"], B=status["B"], M=status["M"],
                remaining_calls=stopped["remaining"]["calls"], reserved_in_journal=reserved,
                exit_code_B=exit_codes[0] if exit_codes else "UNKNOWN")


def _synthetic_suite(folder, original):
    demo = folder / "complete"
    plan = cases.fixture(demo, original, "complete")
    passed, calls, verified = cases.exercise(plan, demo, demo / "attempt.json")
    attempt.require(passed["status"] == "PASS" and calls == verified == ["H", "B", "M"]
                    and passed["remaining"] == dict.fromkeys(attempt.MAXIMUM, 0)
                    and list(passed["receipts"]) == calls, "synthetic_complete")
    journals, refusals = {"complete": passed}, []
    for name, reason in cases.FAILURES.items():
        demo = folder / name
        plan = cases.fixture(demo, original, name)
        journal = demo / "attempt.json"
        stopped, calls, verified = cases.exercise(plan, demo, journal, name)
        outcomes = {key: value["status"] for key, value in stopped["outcomes"].items()}
        attempt.require((stopped["status"], stopped["reason"], outcomes, list(stopped["receipts"]))
                        == ("STOP", reason, {"H": "PASS", "B": "STOP", "M": "UNKNOWN"}, ["H"])
                        and calls == (["H"] if name == "changed_file" else ["H", "B"])
                        and verified == (["H", "B"] if name == "proof_failure" else ["H"]), "synthetic_refusal")
        journals[name] = stopped
        refusals.append(_refusal_row(name, reason, stopped, calls, verified))
        if name == "exit_failure":
            recorded = journal.read_bytes()
            again, calls_again, verified_again = cases.exercise(plan, demo, journal)
            attempt.require(again["status"] == "STOP" and again["reason"] == "repeated_start"
                            and not calls_again and not verified_again and journal.read_bytes() == recorded,
                            "synthetic_repeat")
            refusals.append(_refusal_row("repeated_start", again["reason"], stopped, calls_again, verified_again))
            journals["repeated_start"] = dict(again, unchanged_journal_sha256=attempt.digest(recorded),
                                               recorded_attempt=name)
    return journals, refusals


def run(root, output):
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        real = attempt.check(root, work / "prepared")
        attempt.require(real["status"] == attempt.AUTH, f"preparation: {real['status']} {real['reason']}")
        journals, refusals = _synthetic_suite(work / "synthetic", real["plan"])
    source_hash = attempt.digest((root / attempt.PLAN).read_bytes())
    attempt.require(source_hash == attempt.pins()["files"][str(attempt.PLAN)] and real["plan"]["records"] == [],
                    "real_journal_changed")
    summary = dict(
        revision=attempt.pins()["revision"], scope=real["scope"], authorization=real["authorization"],
        status=real["status"], submission=real["submission"], proof_status=real["proof_status"],
        runtime_status=real["runtime_status"], runtime_reason=real["runtime_reason"],
        environment_requirements=real["environment_requirements"], real_attempt_sha256=source_hash,
        real_records=0, real_calls=real["real_calls"], available_searches=real["plan"]["available_searches"],
        proposed_maximum=real["plan"]["proposed_maximum"], prepared_jobs=len(real["prepared"]),
        prepared_files=sum(row["files"] for row in real["prepared"]), february_gate_cases=real["february_cases"],
        synthetic_receipts=len(journals["complete"]["receipts"]), synthetic_refusals=len(refusals),
        real_fe=real["fe_status"], fe_payment=real["fe_payment"], fe_cash_available=real["fe_cash_available"],
        last_close=real["last_close"], accounts_advanced=0, trades=0, annual_risk="NOT_RUN",
    )
    output.mkdir(parents=True)
    _csv(output / "preparation.csv", real["prepared"])
    _csv(output / "refusals.csv", refusals)
    _write_json(output / "synthetic_journal.json", dict(scope=simulation.SCOPE, authorization=attempt.AUTH, runs=journals))
    _write_json(output / "result.json", summary)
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
    print(f"PASS: {info['prepared_jobs']} папки, {info['prepared_files']} файлов, "
          f"{info['synthetic_refusals']} отказов, реальный вызов {info['status']}")
