"""Запись только публичного итога R171 Sol 2"""

import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description="Сводный учет исполнений R171 Sol 2")
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    root, out = args.root.resolve(), args.out.resolve()
    if out.is_relative_to(root):
        parser.error("Нужен новый каталог выхода вне копии")
    out.mkdir(parents=True)
    sys.path.insert(0, str(root / "research/hq_reviews"))

    reason = "INPUT"
    try:
        from r171 import feed
        from r171.results.sol_2.api import execute

        rows = feed.panel(args.data)
        reason = "EXECUTION"
        result = execute(rows)
        feed.require(
            all(
                row["active"] == 205 and row["cancelled"] == row["blocked_after_cancel"]
                for row in result.values()
            ),
            "Сводка исполнений",
        )
    except (ArithmeticError, ImportError, LookupError, OSError, TypeError, ValueError):
        payload = {"status": "STOP", "scope": "R171_SOL_2", "reason": reason, "result": None}
    else:
        payload = {"result": result}
    (out / "summary.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return int(payload["result"] is None)


if __name__ == "__main__":
    raise SystemExit(main())
