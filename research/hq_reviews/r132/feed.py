"""Входы R132 и единая арифметика издержек на фиксированных целевых долях"""

import gzip
import json
import sys
from fractions import Fraction
from hashlib import sha256
from itertools import islice
from math import fsum, isfinite
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r131 import feed as previous
from r131.results.sol_2.api import align

BOOKS = ("H", "B", "M", "E")
BPS = (0, 1, 5, 10, 25, 50, 100)
DAYS, CALENDAR, END = previous.DAYS, previous.CALENDAR, previous.END
FIRST, LAST, LATE = DAYS[0], DAYS[-1], "2010-07-30"
FEE = previous.FEE
sessions, actual = previous.sessions, previous.actual
historical, scenarios, equal = previous.historical, previous.scenarios, previous.equal


def prior(root):
    return Path(root).parent / "r131"


def _goals(order, n):
    x = tuple(order["x"])
    a = 1 - order["fee"]
    if (
        len(x) != n
        or not 0 < a <= 1
        or any(not 0 <= v <= 0.1 * a + 1e-10 for v in x)
        or fsum(x) > 0.8 * a + 1e-10
    ):
        raise ValueError("Целевые доли")
    return x


def records(root, *, first=FIRST, through=LAST):
    """Только состояние на сигнале и решения исходной версии R131"""
    if first not in DAYS or through not in DAYS or first > through:
        raise ValueError("Интервал сигналов")
    path = Path(root) / "targets.gz"
    if (
        sha256(path.read_bytes()).hexdigest()
        != (HERE / "local.sha256").read_text().split()[0]
    ):
        raise ValueError("Версия решений R131")
    jobs = previous.jobs(prior(root), first=first, through=through)
    with gzip.open(path, "rt", encoding="utf-8") as f:
        lines = islice(
            f, DAYS.index(first), None if through == LAST else DAYS.index(through) + 1
        )
        for job, line in zip(jobs, lines, strict=True):
            row = json.loads(line)
            orders, nodes = row["orders"], row["nodes"]
            n = len(job["keys"])
            if row["day"] != job["day"] or set(orders) != set(BOOKS):
                raise ValueError("Состав решений")
            if job["ready"]:
                if np.shape(nodes) != (n, 9) or not np.isfinite(nodes).all():
                    raise ValueError("Прогноз B")
            elif nodes is not None:
                raise ValueError("Лишний прогноз")
            for order in orders.values():
                order["x"] = _goals(order, n)
                if (
                    order["prior"] not in ("STRICT", "FLAT")
                    or not 0 < order["nav"] < float("inf")
                    or abs(order["turnover"] * FEE - order["fee"]) > 1e-12
                ):
                    raise ValueError("Входящий счет")
            yield job, orders, nodes


def outcomes(root, **options):
    yield from previous.outcomes(prior(root), **options)


def signals(root, **options):
    yield from previous.signals(prior(root), **options)


def accounts(root, **options):
    yield from previous.accounts(prior(root), **options)


def _rate(bp):
    if type(bp) is not int or bp not in BPS:
        raise ValueError("Ставка вне сетки")
    return Fraction(bp, 10000)


def fixed(job, order, positions, *, fee=FEE, slip_bp=0):
    """Сохранить доли после затрат и пересчитать оборот из собственных позиций"""
    s = float(_rate(slip_bp))
    if fee not in (0, FEE) or (fee == 0 and s):
        raise ValueError("Сочетание ставок")
    c, e = align(job, positions)
    targets = _goals(order, len(c))
    y = tuple(v / (1 - order["fee"]) for v in targets)
    a = 1.0
    for _ in range(16):
        x = tuple(a * v for v in y)
        buys = fsum(max(v - old, 0.0) for v, old in zip(x, c))
        sells = fsum((e, *(max(old - v, 0.0) for v, old in zip(x, c))))
        commission = fee * ((1 + s) * buys + (1 - s) * sells)
        slippage = s * (buys + sells)
        cost = commission + slippage
        if abs(a - (1 - cost)) <= 1e-15 and 0 < a <= 1:
            return dict(
                x=x,
                A=a,
                turnover=buys + sells,
                buys=buys,
                sells=sells,
                cost=cost,
                commission=commission,
                slippage=slippage,
            )
        a = 1 - cost
    raise ValueError("Нет сходимости расходов")


def settle(job, point, nav, returns, *, missing=0):
    """Закрыть месяц на заданных долях с одной явной заменой неизвестных изменений"""
    x = point["x"]
    if (
        not 0 < nav < float("inf")
        or len(returns) != len(x)
        or len(job["keys"]) != len(x)
        or missing not in (-1, 0, 1)
    ):
        raise ValueError("Входы оценки")
    changes = tuple(
        (missing if v > 0 else 0) if r is None else previous.finite(r)
        for v, r in zip(x, returns)
    )
    weight = fsum(v for v, r in zip(x, returns) if r is None)
    a = point["A"]
    multiplier = fsum((a, *(v * r for v, r in zip(x, changes))))
    if not (
        0 < a <= 1 and fsum(x) <= a and multiplier > 0 and isfinite(nav * multiplier)
    ):
        raise ValueError("Баланс")
    positions = {
        k: v * (1 + r) / multiplier for k, v, r in zip(job["keys"], x, changes)
    }
    return dict(
        nav=nav * multiplier,
        positions=positions,
        cash=nav * (a - fsum(x)),
        multiplier=multiplier,
        missing_weight=weight,
    )


def size_at(job, signal, x, nav, frame, slip_bp):
    """Q = floor(x NAV / ((1+s) P)), все доли расходов от исходного NAV"""
    from r131.results.sol_4.api import size

    return size(job, signal, x, Fraction(str(nav)) / (1 + _rate(slip_bp)), frame)
