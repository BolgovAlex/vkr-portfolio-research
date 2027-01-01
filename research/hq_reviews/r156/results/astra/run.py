"""Условная проверка R156 на четырех сохраненных счетах без открытия исходов"""

import csv
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r156 import feed
from r156.results.astra.api import growth
from r156.results.astra.report import section


# Число допусков при независимости и число таких допусков без гарантии в R155
REFERENCE = {"H": (199, 48), "B": (190, 63), "M": (199, 48), "E": (199, 72)}


def _verify_risk(row):
    x, y, den = sorted(row["x"]), sorted(row["y"]), row["den"]
    feed.require(len(x) == len(y) == 49, "Полугодовые выборки")
    feed.require(tuple(a * b - den for a, b in zip(x, reversed(y), strict=True))
                 == row["diff"], "Противоположные ранги")
    # Минимум третьего произведения по возрастанию достигается на двух нижних тройках
    third = max(x[i] * y[2 - i] for i in range(3))
    feed.require(row["q_max"] == Fraction(den - third, den), "Верхняя граница VaR")
    independent = 20 * row["bad_ind"] <= 49 ** 2
    disputed = independent and 4 * third < 3 * den
    feed.require(independent == (row["q_ind"] <= feed.LIMIT)
                 and disputed == (row["q_ind"] <= feed.LIMIT < row["q_max"]),
                 "Совпадение критерия R155")
    return independent, disputed


def _check_choice(row):
    lo, hi = row["lo"], row["hi"]
    u, v = row["cap_i"], row["cap_r"]
    zi, zr = row["z_i"], row["z_r"]
    feed.require(feed.ZERO <= lo <= hi <= feed.ONE and hi - lo <= Fraction(1, 1 << 48)
                 and (u, v) == (feed.cap(row["q_ind"]), feed.cap(row["q_max"]))
                 and (zi, zr) == (min(u, lo), min(v, lo)), "Скобка и доли")
    feed.require(zr * row["q_max"] <= feed.LIMIT and zi * row["q_ind"] <= feed.LIMIT
                 and row["changed"] == (zr < zi) == (zi * row["q_max"] > feed.LIMIT),
                 "Согласование решений")
    if v < u:
        # При меньшем потолке z* > v тогда и только тогда, когда это строгое превышение
        positive = feed.sign_at(row["diff"], row["den"], v) > 0
        feed.require(positive == row["changed"], "Точный знак и нижняя граница скобки")


def compare(book, rows):
    feed.require(len(rows) == feed.ORIGINS == 199, "Число дат")
    result = growth(rows)
    passed = disputed = affected = changes = 0
    full_i = full_r = zero = full = 0
    for t, row in enumerate(rows, start=60):
        feed.require(row["t"] == t, "Порядок сигналов")
        ok, sensitive = _verify_risk(row)
        _check_choice(row)
        passed += ok
        disputed += sensitive
        affected += sensitive and row["changed"]
        changes += row["changed"]
        zero += row["hi"] == 0
        full += row["lo"] == 1
        full_i += row["z_i"] == 1
        full_r += row["z_r"] == 1

    feed.require((passed, disputed) == REFERENCE[book], "Сопоставление с R155")
    feed.require((zero, full, changes) == (result["zero"], result["full"], result["shrunk"])
                 and zero + result["inside"] + full == len(rows)
                 and full_r <= full_i <= full, "Классификация максимумов")
    feed.require(result["false_pass"] <= result["reverse_low"] <= len(rows),
                 "Сравнение худших связей")
    extra = dict(book=book, full_i=full_i, full_r=full_r, disputed=disputed, affected=affected)
    return result, extra


def aggregate(panel) -> tuple[dict, list[dict]]:
    feed.require(set(panel) == set(feed.BOOKS) == set(REFERENCE), "Состав счетов")
    books, extra = {}, []
    for book in REFERENCE:
        books[book], detail = compare(book, panel[book])
        extra.append(detail)
    return {"books": books}, extra


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    try:
        panel = feed.panel(Path(data))
        result, extra = aggregate(panel)
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, StopIteration):
        (out / "summary.json").write_text('{"books": {}, "status": "STOP"}\n', encoding="utf-8")
        (out / "section.md").write_text(
            "STOP - входы или согласование решений не прошли проверку, вывод UNKNOWN\n",
            encoding="utf-8")
        raise SystemExit("STOP") from None
    with (out / "constraints.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(extra[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(extra)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result, extra).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
