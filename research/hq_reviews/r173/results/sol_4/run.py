"""Открытые границы чувствительности к наценке R173"""

import json
from pathlib import Path
import sys


def _calculate(root, data):
    sys.path[:0] = [str(root / "research/hq_reviews"), str(Path(__file__).resolve().parent)]
    from r173 import feed
    from api import slippage

    rows = feed.panel(data)
    if not any(row["fit"] is not None for row in rows):
        return {"status": "UNKNOWN", "reason": "Нет дат с оцененным прогнозом"}
    return slippage(rows)


def main(root, out, data):
    try:
        out.mkdir(parents=True, exist_ok=False)
    except Exception:
        print("STOP")
        return 1

    try:
        result = _calculate(root.resolve(), data)
    except Exception as error:
        if isinstance(error, ValueError) and error.args == ("UNKNOWN - изменение позиции",):
            result = {"status": "UNKNOWN", "reason": "Отсутствует обязательный исход"}
        else:
            result = {"status": "STOP", "reason": "Сбой чтения входа или проверки цен"}

    try:
        with (out / "summary.json").open("x", encoding="utf-8") as handle:
            json.dump({"result": result}, handle, indent=2, allow_nan=False)
            handle.write("\n")
    except Exception:
        print("STOP")
        return 1

    if "status" in result:
        print(result["status"])
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("STOP")
        sys.exit(1)
    sys.exit(main(*map(Path, sys.argv[1:])))
