"""Будущая отдельная команда R22 для одного уже подготовленного счета"""

from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from solver.account import TARGETS, Refusal, json_document, require
from solver.future import certify_cases
from solver.proof import CASES, load_problem, target_rows
from solver.wire import PLAN, checked_plan, csv_bytes, hash_bytes, json_bytes


def main():
    plan = json_document(HERE / PLAN, (PLAN,))
    key = ("M", plan["date"])
    plan = checked_plan(HERE, key)
    account, cases = load_problem(HERE)
    require(account.key == key and all(cases[name].matrix_sha256 == plan["matrix_sha256"][name.split("/")[0]]
                                      for name in CASES), key, "задача отличается от описи")
    output = HERE / "evidence"
    output.mkdir(exist_ok=False)
    try:
        from solver.search import check_environment, discover
        check_environment()
    except ImportError as error:
        status = "UNKNOWN"
        report = dict(status=status, model=key[0], signal=key[1], request_sha256=plan["request_sha256"],
                      searches=0, issues=[dict(key=key, reason=f"среда R22: {error}")], cases={})
    else:
        candidates, records, issues = certify_cases(account, cases, discover)
        rows = None
        if not issues:
            rows, issues = target_rows(account, {name: records[name]["proof"] for name in CASES})
        count = sum(item["search_calls"] for item in candidates.values())
        status = "STOP" if any(item.get("status") == "STOP" for item in issues) else "UNKNOWN" if issues else "PASS"
        report = dict(status=status, model=key[0], signal=key[1], request_sha256=plan["request_sha256"],
                      searches=count, issues=issues, cases=records)
        candidate_bytes = json_bytes(candidates)
        (output / "candidates.json").write_bytes(candidate_bytes)
        report["candidates_sha256"] = hash_bytes(candidate_bytes)
        if status == "PASS":
            require(count == 4 and rows is not None, key, "не получены четыре однократных результата")
            targets = csv_bytes(TARGETS, rows)
            (output / "targets.csv").write_bytes(targets)
            report["targets_sha256"] = hash_bytes(targets)
    (output / "certificates.json").write_bytes(json_bytes(report))
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[status]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Refusal as error:
        print(str(error), file=sys.stderr)
        sys.exit(2 if error.issue["status"] == "STOP" else 3)
