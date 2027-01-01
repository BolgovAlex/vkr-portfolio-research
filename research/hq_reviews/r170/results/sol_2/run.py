"""Открытые счетчики локальных исходов R170"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import outcomes


def _panel(data):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from r170 import feed

    return feed.panel(Path(data), with_close=True)


def calculate(data):
    try:
        rows = _panel(data)
        if len(rows) != 270 or sum(row["ready"] for row in rows) != 205:
            raise ValueError("Окно")
    except (ArithmeticError, ImportError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {
            "result": None, "status": "STOP",
            "reason": "Проверка календаря, готовых предложений или закрытий",
            "boundary": "Полный вход не подтвержден",
        }
    try:
        return {"result": outcomes(rows)}
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return {
            "result": None, "status": "STOP",
            "reason": "Сверка допуска, кассы или стоимости портфеля",
            "boundary": "Вход прочитан, полное сравнение исходов не подтверждено",
        }


def main(root, out, data):
    if Path(root).resolve() != Path(__file__).resolve().parents[5]:
        raise SystemExit("STOP - корень копии не совпадает с путем программы")
    output = Path(out)
    output.mkdir(parents=True, exist_ok=False)
    payload = calculate(data)
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return 2 if payload.get("status") == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
