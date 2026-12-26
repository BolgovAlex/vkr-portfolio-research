"""Численная проверка в папке одной задачи без календаря и архивных ответов"""
import csv
import json
from pathlib import Path
import sys

CASES = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")


def count(value, expected, label):
    from check_math import check
    check(type(value) is int and value == expected, label)


def successful(doc):
    from check_math import check
    check(doc["status"] == "PASS", "process status", "UNKNOWN" if doc["status"] == "UNKNOWN" else "STOP")


def kelly(key):
    from check_math import check, load
    report = load("status.json")
    check(report["key"] == list(key), "Kelly process key")
    successful(report)
    check(report["errors"] == [], "Kelly errors")
    count(report["searches"], 4, "Kelly searches")
    count(report["proofs"], 4, "Kelly proofs")
    records = report["representations"]
    check(type(records) is list, "Kelly process records")
    check(len(records) >= 4, "missing process representation", "UNKNOWN")
    check(len(records) == 4, "extra process representation")
    for record, case in zip(records, CASES, strict=True):
        check(record["key"] == [*key, *case.split("/")], "Kelly representation key")
        successful(record)


def markowitz(key):
    from check_math import check, load
    candidates, certificates = load("candidates.json"), load("certificates.json")
    for doc in (candidates, certificates):
        check((doc["model"], doc["signal"]) == key, "M process key")
        successful(doc)
        count(doc["search_calls"], 4, "M search_calls")
        cases = doc["cases"]
        check(type(cases) is dict and cases.keys() <= set(CASES), "M representation keys")
        check(len(cases) == 4, "M missing representation", "UNKNOWN")
    for name in CASES:
        candidate, cert = candidates["cases"][name], certificates["cases"][name]
        count(candidate["search_calls"], 1, "M case search_calls")
        check(candidate["status"] == "HYPOTHESIS", "M candidate status")
        check(type(candidate["risky_active"]) is bool and candidate["risky_active"] is cert["risky_active"]
              and candidate["labels"] == cert["labels"], "M candidate and certificate differ")


def calculate(process_key, seal):
    import check_math
    import derive
    with Path("input/state.csv").open(encoding="utf-8", newline="") as stream:
        state, = csv.DictReader(stream, strict=True)
    key = state["model"], state["signal"]
    check_math.check(key == process_key and key[0] in ("H", "B", "M"), "packet and process keys differ")
    accepted = []
    if key[0] == "M":
        markowitz(key)
        check_math.markowitz(key, seal, accepted)
    else:
        kelly(key)
        check_math.kelly(key, accepted)
    check_math.check(tuple(accepted) == CASES, "four verified representations required")
    n, raw = derive.markowitz(seal) if key[0] == "M" else derive.kelly()
    check_math.check(n > 0 and raw, "empty quantities")
    return raw


if __name__ == "__main__":
    folder = Path.cwd().resolve()
    sys.path.insert(0, str(folder))
    from isolation import restrict
    restrict(folder)
    try:
        model, signal, seal = sys.argv[1:]
        raw = calculate((model, signal), seal)
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, AttributeError, OSError, csv.Error) as exc:
        issue = getattr(exc, "body", getattr(exc, "issue", {}))
        default = "UNKNOWN" if isinstance(exc, (KeyError, FileNotFoundError)) else "STOP"
        status = issue.get("status", getattr(exc, "status", default))
        reason = issue.get("reason", str(exc) if not isinstance(exc, OSError) else "file access")
        print(json.dumps({"status":status, "reason":reason}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    sys.stdout.buffer.write(raw)
