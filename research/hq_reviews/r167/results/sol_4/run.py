"""Открытые счетчики условных внешних заявок R167"""

import argparse
import json
from pathlib import Path
import sys


def main(root, out, data):
    sys.path[:0] = [str(root / "research/hq_reviews"), str(Path(__file__).resolve().parent)]
    from r167 import feed
    from api import _summarize

    out.mkdir(parents=True, exist_ok=False)
    notes = None
    try:
        rows = feed.panel(data)
    except (OSError, ValueError, StopIteration, KeyError):
        result = {"status": "STOP", "reason": "Общий поток недоступен или не прошел проверку"}
    else:
        if not rows:
            result = {"status": "UNKNOWN", "reason": "Переходы для сравнения отсутствуют"}
        elif len(rows) != 270:
            result = {"status": "STOP", "reason": "Общий календарь неполон"}
        else:
            try:
                result, notes = _summarize(rows)
            except ValueError:
                result = {"status": "STOP", "reason": "Расхождение позиций или баланса исполнения"}

    (out / "summary.json").write_text(json.dumps({"result": result}, indent=2) + "\n", encoding="utf-8")
    if notes is not None:
        print(json.dumps(notes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    main(args.root.resolve(), args.out, args.data)
