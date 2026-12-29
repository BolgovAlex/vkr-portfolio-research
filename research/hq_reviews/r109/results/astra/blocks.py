"""Статистика непрерывных учебных цепочек без обращений к файлам"""

from decimal import Decimal, localcontext
from fractions import Fraction
from math import prod
from typing import NamedTuple


class Drop(NamedTuple):
    depth: Fraction
    peak: int
    trough: int


class Block(NamedTuple):
    number: int
    start: int
    end: int
    draw: Drop
    no_base: Drop

    @property
    def factor(self):
        return Fraction(self.end, self.start)


def log_rate(factor: Fraction, count: int = 1) -> Decimal:
    """Сначала отношение на всем окне, округление логарифма только для выдачи"""
    if factor <= 0 or count <= 0:
        raise ValueError("STOP logarithm")
    with localcontext() as ctx:
        ctx.prec = 70
        return (Decimal(factor.numerator) / Decimal(factor.denominator)).ln() / count


def sign(x):
    return int(x > 0) - int(x < 0)


def drawdown(values, first=0, include_base=True) -> Drop:
    """values[0] - база перед шагом first, остальные значения - закрытия"""
    if len(values) < 2:
        raise ValueError("UNKNOWN closes")
    if any(v is None for v in values):
        raise ValueError("UNKNOWN nav")
    if any(type(v) is not int or v <= 0 for v in values):
        raise ValueError("STOP nav")
    peak_index = 0 if include_base else 1
    best = Drop(Fraction(-1), first - 1, first)
    for i, value in enumerate(values[1:], 1):
        if value > values[peak_index]:
            peak_index = i
        depth = Fraction(values[peak_index] - value, values[peak_index])
        if depth > best.depth:
            best = Drop(depth, first + peak_index - 1, first + i - 1)
    return best


def split(values, width=12) -> list[Block]:
    """Два соседних блока делят одну отметку и ни одного перехода"""
    if type(width) is not int or width < 1:
        raise ValueError("STOP width")
    if len(values) < 2 or (len(values) - 1) % width:
        raise ValueError("UNKNOWN incomplete block")
    result = []
    for first in range(0, len(values) - 1, width):
        part = values[first:first + width + 1]
        result.append(Block(first // width, part[0], part[-1],
                            drawdown(part, first), drawdown(part, first, False)))
    if prod(b.factor for b in result) != Fraction(values[-1], values[0]):
        raise ArithmeticError("STOP block product")
    return result


class Tail(NamedTuple):
    mean: Fraction
    indices: tuple[int, ...]
    next_loss: Fraction

    def excluding(self, losses, i):
        if i not in self.indices:
            return self.mean
        return self.mean - (losses[i] - self.next_loss) / len(self.indices)


def tail(losses, size=5) -> Tail:
    """Среднее size наибольших потерь и следующая потеря для замены"""
    if type(size) is not int or size < 1:
        raise ValueError("STOP tail size")
    if len(losses) <= size or any(x is None for x in losses):
        raise ValueError("UNKNOWN tail boundary")
    order = sorted(range(len(losses)), key=lambda i: (-losses[i], i))
    ids = tuple(order[:size])
    return Tail(sum((Fraction(losses[i]) for i in ids), Fraction()) / size, ids,
                Fraction(losses[order[size]]))


def compare(left, right, size=5):
    """Две согласованные последовательности множителей. Пропуски не исключаем"""
    if len(left) != len(right) or any(v is None for seq in (left, right) for v in seq):
        raise ValueError("UNKNOWN unmatched blocks")
    if any(v <= 0 or type(v) not in (int, Fraction) for seq in (left, right) for v in seq):
        raise ValueError("STOP factor")
    n = len(left)
    x, y = [1 - Fraction(v) for v in left], [1 - Fraction(v) for v in right]
    d = [u - v for u, v in zip(x, y, strict=True)]
    tx, ty, td = tail(x, size), tail(y, size), tail(d, size)
    ratios = [Fraction(u, v) for u, v in zip(left, right, strict=True)]
    ratio = prod(ratios, start=Fraction(1))
    over_x = sum((d[i] for i in tx.indices), Fraction()) / size
    right_on_x = sum((y[i] for i in tx.indices), Fraction()) / size
    result: dict = dict(mean_log_gap=log_rate(ratio, n), log_sign=sign(ratio - 1),
                  tail_gap=tx.mean - ty.mean, paired_tail=td.mean,
                  gap_on_left_tail=over_x, pairing_premium=td.mean - over_x,
                  right_selection=ty.mean - right_on_x,
                  left_tail=tx.indices, right_tail=ty.indices, paired_blocks=td.indices,
                  overlap=len(set(tx.indices) & set(ty.indices)),
                  both_gained=sum(x[i] < 0 and y[i] < 0 for i in td.indices),
                  left_lost=sum(x[i] > 0 for i in td.indices))
    if (result["pairing_premium"] < 0 or result["right_selection"] < 0 or
            td.mean - (tx.mean - ty.mean) != result["pairing_premium"] + result["right_selection"]):
        raise ArithmeticError("STOP tail decomposition")

    deleted = []
    for i in range(n):
        remaining = ratio / ratios[i]
        deleted.append(dict(omitted=i, mean_log_gap=log_rate(remaining, n - 1),
                            log_sign=sign(remaining - 1),
                            tail_gap=tx.excluding(x, i) - ty.excluding(y, i),
                            paired_tail=td.excluding(d, i)))
    for row in [result, *deleted]:
        row["gap_sign"] = sign(row["tail_gap"])
        row["paired_sign"] = sign(row["paired_tail"])
    for label, metric in (("log", "mean_log_gap"), ("gap", "tail_gap"), ("paired", "paired_tail")):
        field = label + "_sign"
        result[label + "_changes"] = tuple(r["omitted"] for r in deleted if r[field] != result[field])
        result[label + "_count"] = len(result[label + "_changes"])
        result[label + "_min49"] = min(r[metric] for r in deleted)
        result[label + "_max49"] = max(r[metric] for r in deleted)
    return result, deleted
