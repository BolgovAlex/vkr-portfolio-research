"""Два учебных состава из денег и отдельная оценка на закрытии"""

import argparse
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r172.results.sol_2.account import MissingOutcome, ONE, RATE, ZERO, check_open, close


SAMPLE = {
    "capital": "100000",
    "prices": {"TEST_A": "128", "TEST_B": "77", "TEST_C": "160"},
    "left": {"TEST_A": "0.08", "TEST_C": "0.04"},
    "right": {"TEST_B": "0.05", "TEST_C": "0.10"},
    "limits": {"left": "0.108", "right": "0.12"},
}
SAMPLE_CLOSE = {"TEST_A": "140.80", "TEST_B": "80.85", "TEST_C": "145.60"}


def plan_from(signal):
    capital = Q(signal["capital"])
    names = tuple(signal["prices"])
    prices = tuple(Q(signal["prices"][name]) for name in names)
    if capital <= ZERO or not prices or min(prices) <= ZERO:
        raise ValueError("Капитал и цены")

    weights, limits = [], []
    for side in ("left", "right"):
        target = signal[side]
        if target.keys() - signal["prices"].keys():
            raise ValueError("Цена выпуска")
        x = tuple(Q(target.get(name, 0)) for name in names)
        external = Q(signal["limits"][side])
        if min(x) < ZERO or external < ZERO:
            raise ValueError("Доли и пределы")
        size = sum(x, ZERO)
        w = tuple(v / size for v in x) if size else x
        name_limit = ONE / (10 * max(w) + RATE)
        weights.append(w)
        limits.append(min(size, external, name_limit))

    equity_limit = Q(4, 5) / (ONE + Q(4, 5) * RATE)
    amount = min(*limits, equity_limit)
    fee = RATE * amount
    pair = {
        "amount": amount,
        "fee": fee,
        "cash": ONE - amount - fee,
        "v": tuple(tuple(amount * x for x in w) for w in weights),
    }
    check_open(pair)
    return capital, names, prices, pair


def read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file, parse_float=Q)


def mark(prices, names, pair, marks):
    moves = []
    left, right = pair["v"]
    for i, (name, price) in enumerate(zip(names, prices, strict=True)):
        if not (left[i] or right[i]) or marks.get(name) is None:
            moves.append(None)
            continue
        moves.append(Q(marks[name]) / price - ONE)
    return close(pair, moves)


def money(value):
    return f"{float(value):,.2f}"


def opening_text(capital, names, prices, pair):
    rows = [
        f"Входящий капитал {money(capital)} USD у каждой стороны",
        f"У обеих покупки {money(capital * pair['amount'])} USD, "
        f"комиссия {money(capital * pair['fee'])} USD и касса {money(capital * pair['cash'])} USD",
        f"{'Сторона':<10}{'Выпуск':<12}{'Цена, USD':>12}{'Номинал, USD':>16}{'Акции, точно':>17}",
    ]
    for side, v in zip(("Первая", "Вторая"), pair["v"], strict=True):
        for name, price, notional in zip(names, prices, v, strict=True):
            if notional:
                value = capital * notional
                rows.append(f"{side:<10}{name:<12}{money(price):>12}{money(value):>16}{str(value / price):>17}")
    return rows


def closing_text(capital, g, terms):
    rows = [
        "",
        f"После закрытия у первой стороны {money(capital * g[0])} USD, "
        f"у второй {money(capital * g[1])} USD",
        "Вклад в разность первой стороны и второй, логарифмические б.п.",
    ]
    labels = {
        "left_only": "Только у первой", "right_only": "Только у второй",
        "common": "Общие позиции", "total": "Итого",
    }
    rows.extend(f"{labels[key]:<19}{10000 * value:>12.6f}" for key, value in terms.items())
    return rows


class DemoParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Аргументы")


def main(argv=None):
    parser = DemoParser(prog="app.py", description="Учебный счет R172 без архива")
    parser.add_argument("--signal", type=Path, help="вымышленные параметры входа JSON")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--close", type=Path, help="отдельный JSON с вымышленными ценами закрытия")
    mode.add_argument("--plan-only", action="store_true", help="показать только вход")
    try:
        args = parser.parse_args(argv)
        signal = read_json(args.signal) if args.signal else SAMPLE
        capital, names, prices, pair = plan_from(signal)
        shown = ["Капитал, цены, исходные составы и пределы покупки заданы извне"
                 if args.signal else "Встроенные вымышленные капитал, цены, составы и пределы покупки"]
        shown.extend(opening_text(capital, names, prices, pair))
        if args.close or (not args.signal and not args.plan_only):
            marks = read_json(args.close) if args.close else SAMPLE_CLOSE
            g, terms = mark(prices, names, pair, marks)
            shown.extend(closing_text(capital, g, terms))
        print("\n".join(shown))
    except MissingOutcome:
        print("UNKNOWN - нет цены закрытия для занятой позиции")
        return 1
    except Exception:
        print("STOP - параметры, чтение или расчет")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
