"""Вклад выбранного календарного отрезка в результат пары по архиву R133"""

import argparse
import json
import sys
from pathlib import Path
from decimal import Decimal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r178 import feed
from r178.results.sol_2.api import window


def select(pair, months, first=None, last=None):
    s = feed.series(pair, months)
    start = s[0].year if first is None else first
    end = s[-1].year if last is None else last
    feed.require(
        s[0].year <= start <= end <= s[-1].year, "отрезок вне выбранного горизонта"
    )
    result = window(s, start, end)
    return dict(pair=pair, horizon=months, **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", choices=feed.PAIRS, default="H-M")
    parser.add_argument("--months", type=int, choices=feed.HORIZONS, default=270)
    parser.add_argument("--first", type=int)
    parser.add_argument("--last", type=int)
    parser.add_argument("--json", action="store_true")
    args = vars(parser.parse_args())
    machine = args.pop("json")
    try:
        r = select(**args)
    except ValueError as e:
        parser.error(str(e))
    if machine:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    print(
        f"США   {r['pair']}   {r['start']} -> {r['end']}   {r['months']} мес   {r['phase']}"
    )
    if r["months"] % 12:
        print("Последняя строка - только первое полугодие 2019")
    if args["months"] == 300:
        print("Горизонт 300 мес условный, с июля 2019 есть зависимость от подстановок")
    for leg in (r["left"], r["right"]):
        print(
            f"{leg['book']}   {Decimal(leg['opening_usd']):.2f} -> {Decimal(leg['closing_usd']):.2f} USD"
        )
    print("Вклад года, логарифмические б.п.")
    for row in r["rows"]:
        print(
            f"{row['year']}   {row['months']:2} мес   {Decimal(row['bp']):+10.2f}   {row['phase']}"
        )
    print(f"Разность за период {r['bp']} б.п., среднее за месяц {r['mean_bp']} б.п.")
    print(
        "Дробные позиции, архив разработки, сравнение роста с собственных начальных сумм"
    )


if __name__ == "__main__":
    main()
