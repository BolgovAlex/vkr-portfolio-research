"""Открытый выпуск счетчиков R167"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import evaluate, feed


def calculate(data):
    try:
        rows = feed.panel(Path(data), with_close=True)
        feed.require(len(rows) == 270, "Длина исходного окна")
    except (ArithmeticError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {
            "result": None,
            "status": "STOP",
            "reason": "Проверка входного календаря или закрытий",
            "boundary": "Полный вход не подтвержден",
        }, None
    try:
        result, hb_lock = evaluate(rows)
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return {
            "result": None,
            "status": "STOP",
            "reason": "Сверка кассы или стоимости при полном зачете",
            "boundary": "Полный вход прочитан, полный денежный путь не подтвержден",
        }, None
    return {"result": result}, hb_lock


def main(root, out, data):
    if Path(root).resolve() != Path(__file__).resolve().parents[5]:
        raise SystemExit("STOP - корень копии не совпадает с путем программы")
    output = Path(out)
    output.mkdir(parents=True, exist_ok=False)
    payload, lock = calculate(data)
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    if payload.get("status") == "STOP":
        return 2
    hb = payload["result"]["HB"]["grid"]["0"]
    print(f"HB, зачет 0%, POOL {hb['pool_ok']}, LOCK {lock}, NET {hb['net_ok']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
