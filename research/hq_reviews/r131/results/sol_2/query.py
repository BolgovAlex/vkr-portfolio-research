"""Локальный запрос условного счета E на дату сигнала"""

import argparse
import json
import sys
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131.results.sol_2.driver import path


def request(root, day, *, after=False):
    for row in path(root, through=day, reveal_terminal=after):
        if row["day"] == day or row["status"] == "STOP":
            return row | {"requested_day": day, "policy": "E"}
    raise ValueError("Нет записи по запрошенной дате")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("day")
    parser.add_argument("--after", action="store_true", help="Отдельно показать закрытие этого месяца")
    args = parser.parse_args()
    try:
        answer = request(args.data, args.day, after=args.after)
    except (ValueError, OSError):
        raise SystemExit("STOP - недоступна дата сигнала или нарушены границы входа") from None
    print(json.dumps(answer, ensure_ascii=False, indent=2, allow_nan=False))
