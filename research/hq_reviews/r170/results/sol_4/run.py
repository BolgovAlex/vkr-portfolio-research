"""Открытые счетчики проверки исполнения R170"""

import argparse
import json
from pathlib import Path
import sys


def main(root, out, data):
    sys.path[:0] = [str(root / "research/hq_reviews"), str(Path(__file__).resolve().parent)]
    from r170 import feed
    from api import _summarize

    out.mkdir(parents=True, exist_ok=False)
    details = None
    try:
        rows = feed.panel(data)
    except (OSError, ValueError, StopIteration, KeyError):
        result = {"status": "STOP", "reason": "Общий поток недоступен или не прошел проверку"}
    else:
        if not rows:
            result = {"status": "UNKNOWN", "reason": "Календарные переходы отсутствуют"}
        else:
            try:
                result, details = _summarize(rows)
            except ValueError:
                result = {"status": "STOP", "reason": "Невязка платежа или промежуточного счета"}
    (out / "summary.json").write_text(json.dumps({"result": result}, indent=2) + "\n", encoding="utf-8")
    if details is not None:
        print(json.dumps({"execution_details": details}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    main(args.root.resolve(), args.out, args.data)
