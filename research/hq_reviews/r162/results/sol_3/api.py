"""Кассовый допуск фиксированных покупок на общих календарях"""

from fractions import Fraction
from math import isfinite
from typing import NamedTuple

from r162 import feed


MODES = ((3, 10), (10, 10))
ACCESS = (0, 25, 50, 75, 100)
EPS = Fraction(feed.EPS)


class Stop(ValueError):
    """Денежный вход не соответствует контракту"""


class Funding(NamedTuple):
    need: Fraction
    proceeds: Fraction
    minimum_pct: Fraction

    def deficit(self, pct):
        if pct >= self.minimum_pct:
            return 0.0
        return float(self.need - self.proceeds * Fraction(pct, 100))


def capacity(cash, point):
    """Минимальная доля зачета с учетом допуска денежных сравнений"""
    payment, proceeds = point["payment"], point["proceeds"]
    if not all(map(isfinite, (cash, payment, proceeds))) or min(payment, proceeds) < 0:
        raise Stop("Неверные деньги или суммы сделки")
    need, net = Fraction(payment) - Fraction(cash), Fraction(proceeds)
    if need - net > EPS:
        raise Stop("Нехватка денег при полном зачете выручки")
    required = 100 * (need - EPS) / net if need > EPS else Fraction(0)
    return Funding(need, net, required)


def _counts(base, stressed, dates, k):
    b = tuple(gap > 0 for gap in base)
    s = tuple(gap > 0 for gap in stressed)
    base_count = sum(b)
    additions = sum(not near and far for near, far in zip(b, s, strict=True))
    return dict(base=base_count, low=sum(s[i] if i in dates else x for i, x in enumerate(b)),
                worst=base_count + min(k, additions))


def evaluate(rows):
    """Счетчики и закрытые денежные ряды для проверки публикации"""
    counts, gaps = {}, {}
    k = min(feed.K, len(rows))
    for f, bp in MODES:
        regime = f"{f}/{bp}"
        dates = set(feed.calendar(rows, "HM", f, bp, k=k, side="low"))
        terms = {
            book: tuple(
                (capacity(b["cash"], b["points"][f, 0]), capacity(b["cash"], b["points"][f, bp]))
                for b in (row["books"][book] for row in rows)
            )
            for book in feed.BOOKS
        }
        counts[regime] = {book: {} for book in (*feed.BOOKS, "ANY")}
        for pct in ACCESS:
            baseline, expensive = {}, {}
            key = str(pct)
            for book, states in terms.items():
                base = tuple(pair[0].deficit(pct) for pair in states)
                stress = tuple(pair[1].deficit(pct) for pair in states)
                baseline[book], expensive[book] = base, stress
                counts[regime][book][key] = _counts(base, stress, dates, k)
                gaps[regime, book, key, "base"] = base
                gaps[regime, book, key, "low"] = tuple(
                    stress[i] if i in dates else x for i, x in enumerate(base)
                )

            # Объединение считается внутри месяца при одном и том же режиме цен
            any_base = tuple(max(g) for g in zip(*baseline.values(), strict=True))
            any_stress = tuple(max(g) for g in zip(*expensive.values(), strict=True))
            counts[regime]["ANY"][key] = _counts(any_base, any_stress, dates, k)
    return counts, gaps


def funding(rows):
    """Полные счетчики для сборки. Денежные ряды остаются внутри вызова"""
    return evaluate(rows)[0]
