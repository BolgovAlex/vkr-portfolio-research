#!/usr/bin/env python3
"""Локальная демонстрация SPLIT на вымышленных дробных единицах"""

from fractions import Fraction as Q
from typing import NamedTuple

NAMES = ("Клен", "Маяк", "Север")
MARKS = (10, 20, 20)
START_SHARES = (Q(0), Q(2), Q(47))
WEIGHTS = (Q(1, 10), Q(1, 10), Q(0))
START_CASH = Q(20)
FEE = Q(1, 1000)
LIMIT_BP = 10
ZERO = (Q(0),) * len(NAMES)


class Plan(NamedTuple):
    nav: Q
    sales: tuple
    first: tuple
    second: tuple


def _nominal(quantities, prices=MARKS):
    return sum((q * p for q, p in zip(quantities, prices, strict=True)), Q(0))


def plan():
    sales = (*ZERO[:-1], START_SHARES[-1])
    sale_value = _nominal(sales)
    kept = tuple(q - s for q, s in zip(START_SHARES, sales, strict=True))
    kept_value = _nominal(kept)
    value = START_CASH + _nominal(START_SHARES)
    weight = sum(WEIGHTS)
    s = Q(LIMIT_BP, 10_000)
    # На этой корзине первые две бумаги покупаются, третья продается целиком
    nav = (value - FEE * (sale_value - kept_value) + s * ((1 + FEE) * kept_value + START_CASH)) / (
        1 + weight * (FEE + s * (1 + FEE))
    )
    bought = tuple(nav * w / p - q for w, p, q in zip(WEIGHTS, MARKS, kept, strict=True))
    fraction = START_CASH / ((1 + FEE) * _nominal(bought))
    first = tuple(fraction * q for q in bought)
    second = tuple(q - p for q, p in zip(bought, first, strict=True))
    return Plan(nav, sales, first, second)


def simulate(sold, settled, price_bp):
    package = plan()
    holdings = START_SHARES
    cash, pending, proceeds = START_CASH, Q(0), Q(0)
    first, second, confirmed = ZERO, ZERO, ZERO
    first_paid, second_paid = Q(0), Q(0)

    def state(status, reason):
        value = _nominal(holdings) + cash + pending
        shares = tuple(q * p / value for q, p in zip(holdings, MARKS, strict=True))
        return dict(
            status=status, reason=reason, sold=confirmed, first=first, second=second,
            first_paid=first_paid, second_paid=second_paid, cash=cash, pending=pending,
            proceeds=proceeds, holdings=holdings, weights=shares, nav=value,
        )

    if sold is None:
        return state("UNKNOWN", "нет подтверждения продаж")
    if len(sold) != len(NAMES) or any(
        type(q) not in (int, Q) or not 0 <= q <= expected
        for q, expected in zip(sold, package.sales, strict=True)
    ):
        raise ValueError("Некорректное подтверждение продажи")
    confirmed = sold
    holdings = tuple(q - v for q, v in zip(holdings, confirmed, strict=True))
    proceeds = _nominal(confirmed) * (1 - FEE)
    pending = proceeds
    if confirmed != package.sales:
        if settled is True:
            cash, pending = cash + pending, Q(0)
        return state("STOP", "продажа подтверждена частично")

    first_debit = _nominal(package.first) * (1 + FEE)
    if first_debit > cash:
        return state("STOP", "кассы для первой покупки недостаточно")
    first = package.first
    first_paid = first_debit
    cash -= first_paid
    holdings = tuple(q + b for q, b in zip(holdings, first, strict=True))

    if settled is None:
        return state("UNKNOWN", "нет подтверждения зачисления")
    if not settled:
        return state("WAIT", "выручка еще к расчету")
    cash, pending = cash + pending, Q(0)
    if price_bp is None:
        return state("UNKNOWN", "цена второй покупки неизвестна")
    if price_bp > LIMIT_BP:
        return state("STOP", "цена второй покупки выше предела")
    if price_bp < 0:
        raise ValueError("Сдвиг вне условий демонстрации")

    prices = tuple(p * (1 + Q(price_bp, 10_000)) for p in MARKS)
    debit = _nominal(package.second, prices) * (1 + FEE)
    if debit > cash:
        return state("STOP", "кассы для второй покупки недостаточно")
    target = tuple(q + b for q, b in zip(holdings, package.second, strict=True))
    final_nav = _nominal(target) + cash - debit
    if any(q * p > final_nav * w for q, p, w in zip(target, MARKS, WEIGHTS, strict=True)):
        return state("STOP", "нарушено заданное направление долей")

    second = package.second
    second_paid = debit
    holdings = target
    cash -= second_paid
    return state("DONE", "обе покупки оплачены")


def _fmt(value, digits=2):
    return f"{value:.{digits}f}".replace(".", ",")


def main():
    package = plan()
    print("Вымышленный портфель, количества дробные, цены и платежи в USD")
    print("Начальная касса 20,00, комиссия 0,10%, предел второй цены +10 б.п. (0,10%)")
    print("Продажа и первая покупка по отметкам, котировка второй покупки указана отдельно")
    for name, price, old, target in zip(NAMES, MARKS, START_SHARES, WEIGHTS, strict=True):
        print(f"{name}: позиция {_fmt(old, 6)}, отметка {_fmt(price)}, целевой вес {_fmt(100 * target)}%")
    cases = (
        ("Касание предела", package.sales, True, 10),
        ("Частичная продажа", (Q(0), Q(0), Q(46)), False, 10),
        ("Задержка расчета", package.sales, False, 10),
        ("Слишком высокая цена", package.sales, True, 11),
        ("Цена неизвестна", package.sales, True, None),
    )
    for title, sold, settled, bp in cases:
        row = simulate(sold, settled, bp)
        print(f"\n{title} - {row['status']}, {row['reason']}")
        print("Бумага | продано | куплено 1 | котировка 2 | куплено 2 | остаток | доля")
        for i, name in enumerate(NAMES):
            quote = _fmt(MARKS[i] * (1 + Q(bp, 10_000)), 4) if bp is not None and package.second[i] else "-"
            print(
                f"{name} | {_fmt(row['sold'][i], 6)} | {_fmt(row['first'][i], 6)} | {quote} | "
                f"{_fmt(row['second'][i], 6)} | {_fmt(row['holdings'][i], 6)} | {_fmt(100 * row['weights'][i], 4)}%"
            )
        print(
            f"Чистая выручка {_fmt(row['proceeds'], 4)}, первая оплата {_fmt(row['first_paid'], 4)}, "
            f"вторая оплата {_fmt(row['second_paid'], 4)}"
        )
        print(
            f"Касса {_fmt(row['cash'], 4)}, к расчету {_fmt(row['pending'], 4)}, "
            f"NAV по отметкам {_fmt(row['nav'], 4)}"
        )


if __name__ == "__main__":
    main()
