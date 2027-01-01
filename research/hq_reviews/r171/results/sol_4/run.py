"""Открытая сводка отправок последовательными группами R171"""

import argparse
import json
from pathlib import Path
import sys


def main(root, out, data):
    sys.path[:0] = [str(root / "research/hq_reviews"), str(Path(__file__).resolve().parent)]
    from r171 import feed
    from api import batches

    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(data)
    except (OSError, ValueError, StopIteration, KeyError):
        result = {"status": "STOP", "reason": "Общий поток недоступен или не прошел проверку"}
    else:
        if not rows:
            result = {"status": "UNKNOWN", "reason": "Календарные переходы отсутствуют"}
        else:
            try:
                result = batches(rows)
            except ValueError:
                result = {"status": "STOP", "reason": "Закрепленный порядок или этап не прошел проверку"}
    (out / "summary.json").write_text(json.dumps({"result": result}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    main(args.root.resolve(), args.out, args.data)
