"""Отчет R182 и текстовый просмотр одного масштаба"""

import json
from pathlib import Path
import sys


_LABELS = {
    "C": "Номинал с переносом",
    "P": "Назначения без цены",
    "U": "Номинал без подтверждения переноса",
    "Z": "Назначения ниже одной акции",
    "R": "Остаток после округления покупок",
}
_ZERO_NOTES = {
    "ZERO_COUNT": "ноль по счетчику",
    "SOURCE_ZERO_POSITIVE_POSSIBLE": "возможна малая положительная сумма",
    "BELOW_DISPLAY_CENT": "округлено до нуля в показе",
}


def _interval(bounds):
    return f"[{bounds['low']}, {bounds['high']}]"


def _view(key, result):
    lines = [
        f"Книга {key} | Назначения {result['budget_usd']} USD",
        "Статья | Оценка, USD | Границы, USD",
    ]
    for part, label in _LABELS.items():
        amount = result["parts_usd"][part]
        interval = _interval(result["part_bounds_usd"][part])
        tag = _ZERO_NOTES.get(result["part_status"][part])
        note = f" ({tag})" if tag else ""
        lines.append(f"{part}  {label} | {amount} | {interval}{note}")
    gap = result["price_vs_rounding"]
    return "\n".join(lines + [
        f"Разность P и суммы Z + R | {gap['gap_usd']} | {_interval(gap['gap_bounds_usd'])}",
        f"Комиссия 3 б.п. | {result['fee_usd']} | {_interval(result['fee_bounds_usd'])}",
        f"Остаток после округления пяти статей | {result['balance_usd']} USD",
    ])


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 and (len(args) != 5 or args[2] != "--scale"):
        print("STOP")
        return 2
    try:
        here = Path(__file__).resolve()
        root = Path(args[0]).resolve(strict=True)
        out = Path(args[1]).resolve()
        if root != here.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("Нужны корень копии и новый внешний каталог")
        sys.path[:0] = [str(here.parents[3]), str(here.parent)]
        from api import scale, study
        from r182 import feed

        view = None
        if len(args) == 2:
            result = study()
        else:
            b = feed.book(args[3])
            result = scale(b, args[4])
            view = _view(b.key, result)
        payload = json.dumps({"result": result}, ensure_ascii=False, indent=2) + "\n"
        out.mkdir(parents=True)
        pending = out / ".summary.tmp"
        try:
            pending.write_text(payload, encoding="utf-8")
            pending.replace(out / "summary.json")
        finally:
            pending.unlink(missing_ok=True)
        if view is not None:
            print(view)
    except Exception:
        print("STOP")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
