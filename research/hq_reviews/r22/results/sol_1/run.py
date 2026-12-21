"""Найти одну грань Марковица на сигнале и проверить ее точно"""

import argparse
import csv
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from proof import CASES, Refusal, exact_face, load_problem, target_rows


TARGET_COLUMNS = ("model", "signal", "security_id", "rule_status", "target_shares")


def certify_cases(account, cases, discover):
    proposed, certified, issues = {}, {}, []
    for name in CASES:
        case = cases[name]
        candidate = discover(case)
        proposed[name] = candidate
        labels, risky_active = candidate.get("labels"), candidate.get("risky_active")
        if candidate["status"] == "HYPOTHESIS":
            try:
                proof = exact_face(case, labels, risky_active)
            except Refusal as err:
                proof = {"status": err.issue["status"], "errors": [err.issue]}
        else:
            proof = {"status": "UNKNOWN", "errors": [{
                "check": "candidate", "reason": candidate["reason"], "security_id": candidate.get("security_id"),
            }]}
        certified[name] = {
            "matrix_sha256": case.matrix_sha256,
            "labels": labels,
            "risky_active": risky_active,
            "proof": proof,
        }
        if proof["status"] != "CERTIFIED":
            for error in proof["errors"]:
                sid = error.get("security_id")
                issues.append({"key": (*account.key, sid) if sid else account.key, "case": name,
                               "status": proof["status"], **error})
    return proposed, certified, issues


def evaluate(source):
    account, cases = load_problem(source)
    try:
        from search import check_environment, discover
        check_environment()
    except ImportError as err:
        raise Refusal("UNKNOWN", account.key, f"среда поиска: {err}") from None
    candidates, certificates, issues = certify_cases(account, cases, discover)
    rows = None
    if not issues:
        rows, issues = target_rows(account, {name: certificates[name]["proof"] for name in CASES})
    status = "STOP" if any(item.get("status") == "STOP" for item in issues) else "UNKNOWN" if issues else "PASS"
    report = {
        "status": status,
        "model": account.key[0], "signal": account.signal,
        "search_calls": sum(result["search_calls"] for result in candidates.values()),
        "cases": certificates, "issues": issues,
    }
    return rows if not issues else None, candidates, report


def write_result(directory, rows, candidates, report):
    candidate_log = {key: report[key] for key in ("status", "model", "signal", "search_calls")}
    candidate_log["cases"] = candidates
    for name, value in (("candidates.json", candidate_log), ("certificates.json", report)):
        text = json.dumps(value, default=str, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        (directory / name).write_text(text + "\n", encoding="utf-8")
    if rows is not None:
        staged = directory / "targets.csv.tmp"
        with staged.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(TARGET_COLUMNS)
            writer.writerows(rows)
        staged.rename(directory / "targets.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir()
    except OSError as err:
        print(f"STOP {args.output}: {err}", file=sys.stderr)
        return 1
    try:
        rows, candidates, report = evaluate(args.input)
    except Refusal as err:
        key = err.issue["key"]
        rows, candidates = None, {}
        signal = key[1] if len(key) > 1 and key[0] == "M" and isinstance(key[1], str) and "-" in key[1] else None
        report = {"status": err.issue["status"], "model": "M", "signal": signal,
                  "search_calls": 0, "cases": {}, "issues": [err.issue]}
    try:
        write_result(args.output, rows, candidates, report)
    except OSError as err:
        print(f"STOP {args.output}: {err}", file=sys.stderr)
        return 1
    if report["status"] != "PASS":
        first = report["issues"][0]
        print(f"{report['status']} {first['key']}: {first.get('reason') or first.get('check')}", file=sys.stderr)
        return 1
    print(f"PASS M {report['signal']} {len(rows)} keys {len(report['cases'])} certificates "
          f"{report['search_calls']} searches")
    return 0


if __name__ == "__main__":
    sys.exit(main())
