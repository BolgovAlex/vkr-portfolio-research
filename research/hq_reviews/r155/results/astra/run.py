"""Проверка допуска по четырем счетам на сигналах без будущих исходов"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r155 import feed
from r155.results.astra.api import bounds
from r155.results.astra.report import section


def _check(row, low, high):
    n = feed.PAIRS
    x, y, den = row["x"], row["y"], row["den"]
    feed.require(len(x) == len(y) == n and row["unit"] ** 2 == den, "Шкала и число пар")
    adj, ind = row["bad_adj"], row["bad_ind"]
    feed.require(low <= adj <= high and low * n <= ind <= high * n, "Связи вне границ")
    feed.require((20 * adj <= n) == (row["q_adj"] <= feed.LIMIT)
                 and (20 * ind <= n * n) == (row["q_ind"] <= feed.LIMIT), "Критерий VaR")

    # Независимая проверка основной границы по трем наименьшим с каждой стороны
    k = n // 20 + 1
    small_x, small_y = sorted(x)[:k], sorted(y)[:k]
    possible = all(4 * a * b < 3 * den for a, b in zip(small_x, reversed(small_y), strict=True))
    feed.require(possible == (high >= k), "Проверка возможности нарушения")
    return possible and row["q_ind"] <= feed.LIMIT


def _pct(count, total):
    return 100 * count / total if total else "UNKNOWN"


def summarize(book, rows) -> tuple[dict, dict]:
    feed.require(len(rows) == feed.ORIGINS, "Длина панели")
    limits = bounds(rows)
    n = feed.PAIRS
    always = never = adj = ind = main = alternate = 0
    splits = dict(both_pass=0, historical_only=0, independent_only=0, both_fail=0)
    for t, (row, lo, hi) in enumerate(zip(rows, limits["low"], limits["high"], strict=True),
                                      start=feed.HISTORY):
        feed.require(row["t"] == t, "Порядок дат")
        alternate += _check(row, lo, hi)
        a = 20 * row["bad_adj"] <= n
        b = 20 * row["bad_ind"] <= n * n
        adj += a
        ind += b
        if 20 * hi <= n:
            always += 1
        elif 20 * lo > n:
            never += 1
        else:
            main += b
            label = ("both_pass" if b else "historical_only") if a else (
                "independent_only" if b else "both_fail")
            splits[label] += 1
    depends = sum(splits.values())
    feed.require(always + depends + never == len(rows)
                 and adj == always + splits["both_pass"] + splits["historical_only"]
                 and main == alternate == ind - always
                 and main == splits["both_pass"] + splits["independent_only"], "Итоги допуска")
    totals = dict(book=book, dates=len(rows), historical_pass=adj, independent_pass=ind,
                  always_pass=always, never_pass=never, depends=depends,
                  independent_unprotected=main, pct_all=_pct(main, len(rows)),
                  pct_independent=_pct(main, ind))
    return totals, dict(book=book, **splits)


def aggregate(panel) -> dict:
    feed.require(set(panel) == set(feed.BOOKS) == {"H", "B", "M", "E"}
                 and feed.PAIRS == 49 and feed.ORIGINS == 199, "Состав опыта")
    totals, splits = [], []
    for book in ("H", "B", "M", "E"):
        counts, detail = summarize(book, panel[book])
        totals.append(counts)
        splits.append(detail)
    return dict(status="PASS", primary_exists=totals[0]["independent_unprotected"] > 0,
                totals=totals, conditional=splits, independent_market_risk="UNKNOWN",
                state_compatibility="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    try:
        panel = feed.panel(Path(data))
        result: dict = aggregate(panel)
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, StopIteration):
        result = dict(status="STOP", reason="Нарушение входного контракта или проверки границ",
                      primary_exists="UNKNOWN")
    for name in ("totals", "conditional"):
        records = result.get(name)
        if records:
            with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")
    if result["status"] == "STOP":
        raise SystemExit("STOP")


if __name__ == "__main__":
    main()
