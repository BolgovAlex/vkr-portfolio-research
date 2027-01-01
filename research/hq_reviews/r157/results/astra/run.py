"""Проверка по сохраненным сигналам R157 до открытия последующих исходов"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r157 import feed
from r157.results.astra.api import components
from r157.results.astra.report import section


def summarize(rows):
    feed.require(len(rows) == feed.ORIGINS == 199, "Число дат")
    for t, row in enumerate(rows, start=60):
        feed.require(row["t"] == t and row["cap_d"] <= row["cap_s"] <= row["cap_r"]
                     and (row["z_r"] > row["cap_d"]) == row["cut_d"], "Панель R157")
    counts = components(rows)
    feed.require(counts["full"] == sum(row["cap_d"] < 1 for row in rows)
                 and counts["missed_full"] == counts["full"] - counts["separate"]
                 and counts["missed_full"] <= counts["gap"] <= counts["full"]
                 and counts["missed_r"] <= min(counts["gap"], sum(r["cut_d"] for r in rows)),
                 "Согласование счетчиков")
    return counts


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    try:
        panel = feed.panel(Path(data))
        if not isinstance(panel, dict):
            raise ValueError("Ожидалась панель без последующих исходов")
        books = ("H", "B", "M", "E")
        feed.require(set(panel) == set(feed.BOOKS) == set(books), "Состав счетов")
        result = {"books": {k: summarize(panel[k]) for k in books}}
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, StopIteration):
        (out / "summary.json").write_text('{"books": {}, "status": "STOP"}\n', encoding="utf-8")
        (out / "section.md").write_text(
            "STOP - входы или согласование границ не прошли проверку, вывод UNKNOWN\n",
            encoding="utf-8")
        raise SystemExit("STOP") from None
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
