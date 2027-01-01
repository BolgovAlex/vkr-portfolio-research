"""Запись годового окна и сводки пятилеток R178 Sol 2"""

import json
from pathlib import Path
import sys


def stopped(reason):
    return {"result": None, "status": "STOP", "reason": reason}


def calculate(root):
    sys.path.insert(0, str(root / "research/hq_reviews"))
    from r178.results.sol_2.api import study

    return {"result": study()}


def main(argv):
    if len(argv) != 2:
        print(json.dumps(stopped("ARGUMENTS")))
        return 2
    try:
        root, out = (Path(arg).resolve() for arg in argv)
        if out.is_relative_to(root):
            raise ValueError
        out.mkdir(parents=True)
    except (OSError, RuntimeError, ValueError):
        print(json.dumps(stopped("OUTPUT")))
        return 1
    try:
        payload = calculate(root)
    except Exception:
        payload = stopped("CALCULATION")
    try:
        with (out / "summary.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError):
        print(json.dumps(stopped("OUTPUT")))
        return 1
    if payload["result"] is None:
        print(json.dumps(payload))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
