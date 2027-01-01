"""Сверка двух целых заявок и счетчики R165"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r165 import feed

FIELDS = ("n", "pending", "both", "first_only", "none", "full_debit_short")
STATUSES = ("IDLE", "STOP", "EXIT", *feed.USABLE)


@dataclass(frozen=True, slots=True)
class Payments:
    first: Fraction
    second_at_mark: Fraction
    net_sales: Fraction
    cash_before_credit: Fraction
    cash_after_second: Fraction

    @property
    def cash_after_credit(self):
        return self.cash_before_credit + self.net_sales

    @property
    def second_at_limit(self):
        return self.second_at_mark * (1 + feed.S)


def reconstruct(row, plan):
    """Точный пересчет из количеств, все величины в долях входящего счета"""
    feed.require(plan["ok"] is True, "STEP не допущен")
    m, z, w = (row[k] for k in ("m", "z", "w"))
    q, sell, first, second = (plan[k] for k in ("q", "sell", "first", "second"))
    for old, goal, s, a, b in zip(m, q, sell, first, second, strict=True):
        feed.require(all(type(k) is int and k >= 0 for k in (old, goal, s, a, b))
                     and s == max(old - goal, 0)
                     and a + b == max(goal - old, 0), "Позиции и заявки")
    p1, p2 = feed.amount(z, first), feed.amount(z, second)
    sold = row["e"] + feed.amount(z, sell)
    spent_first = (1 + feed.F) * p1
    second_at_mark = (1 + feed.F) * p2
    net_sales = (1 - feed.F) * sold
    before = row["cash"] - spent_first
    after = before + net_sales - (1 + feed.S) * second_at_mark
    invested = feed.amount(z, q)
    equity = 1 - feed.F * (p1 + p2 + sold) - feed.S * second_at_mark
    expected = dict(P1=p1, P2=p2, P=p1+p2, sold=sold, before=before,
                    after=after, invested=invested, B=equity)
    feed.require(all(plan[k] == v for k, v in expected.items())
                 and invested + after == equity
                 and min(before, after) >= 0
                 and all(n * p <= equity * weight for n, p, weight in zip(q, z, w, strict=True)),
                 "Касса и доли STEP")
    return Payments(spent_first, second_at_mark, net_sales, before, after)


def _grid(factory):
    return {
        b: {status: {size: factory() for size in feed.SIZES} for status in feed.USABLE}
        for b in feed.BOOKS
    }


def evaluate(rows):
    result = _grid(lambda: dict.fromkeys(FIELDS, 0))
    second_only = _grid(lambda: 0)
    coverage = {b: dict.fromkeys(STATUSES, 0) for b in feed.BOOKS}
    size_sensitive = {
        b: {status: dict.fromkeys(("pending", "stage_pattern", "full_debit_short"), 0)
            for status in feed.USABLE}
        for b in feed.BOOKS
    }
    for entry in rows:
        book, status = (entry[k] for k in ("book", "status"))
        coverage[book][status] += 1
        if status not in feed.USABLE:
            continue
        patterns, shortages = set(), set()
        for size in feed.SIZES:
            row = entry["variants"][size]
            pay = reconstruct(row, row["plans"]["STEP"])
            first, pending = pay.first > 0, pay.second_at_mark > 0
            short = pay.first + pay.second_at_mark > row["cash"]
            group = result[book][status][size]
            group["n"] += 1
            group["pending"] += pending
            group["both"] += first and pending
            group["first_only"] += first and not pending
            group["none"] += not first and not pending
            group["full_debit_short"] += short
            second_only[book][status][size] += pending and not first
            patterns.add((first, pending))
            shortages.add(short)
        changed = size_sensitive[book][status]
        changed["pending"] += len({has_second for _, has_second in patterns}) > 1
        changed["stage_pattern"] += len(patterns) > 1
        changed["full_debit_short"] += len(shortages) > 1
    return result, dict(second_only=second_only, size_sensitive=size_sensitive, coverage=coverage)


def orders(rows):
    """Обязательные счетчики STEP по книгам, покрытию и размеру счета"""
    return evaluate(rows)[0]
