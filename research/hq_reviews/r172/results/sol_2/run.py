"""Публичная сводка R172 Sol 2"""

import json
from pathlib import Path
import sys


def report(status, reason):
    return {"result": None, "status": status, "reason": reason}


def calculate(root, data):
    sys.path.insert(0, str(root / "research/hq_reviews"))
    from r172 import feed
    from r172.results.sol_2.account import MissingOutcome
    from r172.results.sol_2.api import attribution

    try:
        rows = feed.panel(data)
    except ValueError as error:
        if error.args == ("UNKNOWN - изменение позиции",):
            return report("UNKNOWN", "OUTCOME")
        raise
    try:
        return {"result": attribution(rows)}
    except MissingOutcome:
        return report("UNKNOWN", "OUTCOME")


def main(argv):
    if len(argv) != 3:
        print(json.dumps(report("STOP", "ARGUMENTS")))
        return 2
    try:
        root, out, data = map(Path, argv)
        root, out = root.resolve(), out.resolve()
        if out.is_relative_to(root):
            raise ValueError
        out.mkdir(parents=True)
    except (OSError, RuntimeError, ValueError):
        print(json.dumps(report("STOP", "OUTPUT")))
        return 1
    try:
        payload = calculate(root, data)
    except Exception:
        payload = report("STOP", "CALCULATION")
    try:
        with (out / "summary.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError):
        print(json.dumps(report("STOP", "OUTPUT")))
        return 1
    if payload["result"] is None:
        print(json.dumps(payload))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
