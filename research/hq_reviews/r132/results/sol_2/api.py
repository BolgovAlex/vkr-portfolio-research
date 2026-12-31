"""Арифметика счета и сравнения R132"""

from dataclasses import dataclass, field
from math import fsum, isfinite, log

from r131.results.sol_2.api import advance, align
from r132 import feed


START_NAV = 100_000.0
NAV_TOL = 1e-9
WEIGHT_TOL = 1e-10
GAP_TOL = 1e-7
TIE_BPS = 0.0001
VALUES = (-1, 0, 1)
PAIRS = (("B", "H"), ("M", "H"), ("E", "H"), ("B", "M"), ("B", "E"), ("M", "E"))
BRANCH_DAY = "2019-06-28"
MISSING_ENDS = ("2019-07-31", "2019-11-29", "2021-01-29", "2021-05-28", "2021-07-30")


@dataclass(frozen=True)
class Account:
    nav: float = START_NAV
    positions: dict = field(default_factory=dict)
    months: int = 0
    end: str | None = None
    substitutions: int = 0
    turnover: float = 0.0
    fees: float = 0.0
    peak: float = START_NAV
    drawdown: float = 0.0

    def close(self, result, job, turnover, fee, substituted):
        nav = result["nav"]
        peak = max(self.peak, nav)
        if set(result["positions"]) != set(job["keys"]) or not 0 < nav < float("inf"):
            raise ValueError("Конечное состояние счета")
        return Account(
            nav, result["positions"], self.months + 1, job["end"],
            self.substitutions + int(substituted), self.turnover + turnover, self.fees + self.nav * fee,
            peak, max(self.drawdown, 1 - nav / peak),
        )


def relative_error(actual, expected):
    return abs(actual / expected - 1)


def weight_error(actual, expected):
    return max((abs(a - b) for a, b in zip(actual, expected, strict=True)), default=0.0)


def exposure(job, account, x):
    c, e = align(job, account.positions)
    turnover = fsum((e, *(abs(goal - held) for goal, held in zip(x, c, strict=True))))
    return e, turnover, turnover * feed.FEE


def apply_fixed(job, account, point, returns, replacement):
    result: dict = feed.settle(job, point, account.nav, returns, missing=replacement)
    return account.close(result, job, point["turnover"], point["cost"], result["missing_weight"] > 0)


def apply_decision(job, account, x, returns, replacement):
    if replacement not in VALUES:
        raise ValueError("Значение замены вне заданной сетки")
    changes = returns if replacement == 0 else tuple(
        replacement if r is None and goal > 0 else r for goal, r in zip(x, returns, strict=True)
    )
    substituted = any(r is None and goal > 0 for goal, r in zip(x, returns, strict=True))
    result: dict = advance(job, account.nav, account.positions, x, changes)
    if replacement != 0 and result["missing_weight"] != 0:
        raise ValueError("Пропуск после условной оценки")
    return account.close(result, job, result["turnover"], result["fee"], substituted)


def bps(x, y):
    if not (isfinite(x) and isfinite(y) and x > 0 and y > 0):
        raise ValueError("Для логарифмического сравнения нужен положительный капитал")
    return 10_000 * log(x / y)


def sign(value):
    return int(value > TIE_BPS) - int(value < -TIE_BPS)


def outcome_order(books):
    ordered = tuple(sorted(books, key=books.get, reverse=True))
    leaders = tuple(key for key in ordered if sign(bps(books[ordered[0]], books[key])) == 0)
    pairs = tuple(sign(bps(books[left], books[right])) for left, right in PAIRS)
    return ordered, leaders, pairs
