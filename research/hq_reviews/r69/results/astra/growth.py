"""Разложение одного перехода и проверка знака на общей целочисленной шкале"""

from decimal import Context, Decimal
from fractions import Fraction as Q
from typing import NamedTuple

SCALE = 10**50
SOURCES = ("price", "earned", "fee")


def log_bounds(v0, v1):
    """Независимое ограждение прироста в б.п. для сверки сумм"""
    if min(v0, v1) <= 0:
        raise ValueError("STOP NONPOSITIVE_NAV")
    if v0 == v1:
        return Q(0), Q(0)
    ctx = Context(prec=90)

    def enclose(z):
        if z == 1:
            return Q(0), Q(0)
        x = ctx.ln(Decimal(z))
        return Q(ctx.next_minus(x)), Q(ctx.next_plus(x))

    a, b = enclose(v0), enclose(v1)
    return 10_000 * (b[0] - a[1]), 10_000 * (b[1] - a[0])


def factor_bounds(v0, v1):
    """Базисные пункты на одну миллионную USD, включая непрерывное продолжение"""
    if min(v0, v1) <= 0:
        raise ValueError("STOP NONPOSITIVE_NAV")
    if v0 == v1:
        return (Q(10_000, v0),) * 2
    z = Q(v1 - v0, v1 + v0) ** 2
    if z > Q(1, 64):
        lo, hi = log_bounds(min(v0, v1), max(v0, v1))
        return lo / abs(v1 - v0), hi / abs(v1 - v0)
    # Ряд для atanh(u)/u по z = u², без деления на малый прирост
    terms = 32
    part, power = Q(0), Q(1)
    for j in range(terms):
        part += power / (2 * j + 1)
        power *= z
    base = Q(20_000, v0 + v1)
    tail = power / ((2 * terms + 1) * (1 - z))
    return base * part, base * (part + tail)


def factors(v0, v1):
    lo, hi = factor_bounds(v0, v1)
    k = round(SCALE * (lo + hi) / 2)
    if max(abs(k - SCALE * end) for end in (lo, hi)) > 1:
        raise ArithmeticError("UNKNOWN COEFFICIENT_PRECISION")
    return k, round(Q(SCALE * 10_000, v0))


def bp(ticks):
    return format(Q(ticks, SCALE), ".15f")


class Flow(NamedTuple):
    micro: int
    log: int
    simple: int
    error: int

    def minus(self, other):
        return Flow(self.micro - other.micro, self.log - other.log,
                    self.simple - other.simple, self.error + other.error)

    def fields(self) -> dict:
        return dict(gap_micro=self.micro, log_gap_bp=bp(self.log),
                    simple_gap_bp=bp(self.simple), log_minus_simple_bp=bp(self.log - self.simple))


ZERO = Flow(0, 0, 0, 0)


def total(items):
    micro = log = simple = error = 0
    for r in items:
        micro += r.micro
        log += r.log
        simple += r.simple
        error += r.error
    return Flow(micro, log, simple, error)


def allocate(value, k, simple):
    return Flow(value, value * k, value * simple, abs(value))


def check_log(actual, start, end):
    lo, hi = log_bounds(start, end)
    if start == end and actual.log != 0:
        raise ArithmeticError("STOP ZERO_CHANGE")
    if actual.log - actual.error > lo * SCALE or actual.log + actual.error < hi * SCALE:
        raise ArithmeticError("STOP LOG_MISMATCH")


def sign(value):
    if value.log > value.error:
        return 1
    if value.log < -value.error:
        return -1
    if value.log == value.error == 0:
        return 0
    return None


def concentration(groups) -> dict:
    """Свидетельство минимальности по остаткам с учетом ошибок всех слагаемых"""
    net = total(groups.values())
    direction = sign(net)
    if direction is None:
        return dict(status="UNKNOWN", reason="NET_SIGN")
    if direction == 0:
        return dict(status="ZERO", minimum=0, keys=[], remainder_bp=bp(0))
    aligned = lambda key: direction * groups[key].log
    ordered = sorted(groups, key=lambda key: (-aligned(key), key))
    absolute = sorted(groups, key=lambda key: (-abs(groups[key].log), key))
    largest = groups[absolute[0]]
    denom = sum(abs(v.log) for v in groups.values())
    if any(abs(largest.log) - largest.error < abs(groups[key].log) + groups[key].error
           for key in absolute[1:]):
        return dict(status="UNKNOWN", reason="ABSOLUTE_LEADER")
    share_low = Q(abs(largest.log) - largest.error, denom + net.error)
    share_high = Q(abs(largest.log) + largest.error, denom - net.error)
    if format(share_low, ".12f") != format(share_high, ".12f"):
        return dict(status="UNKNOWN", reason="SHARE_PRECISION")

    # Минимум суммы оставшихся нижних границ достигается удалением наибольших из них
    lower = sorted((aligned(key) - groups[key].error for key in groups), reverse=True)
    lower_before = sum(lower)
    remaining = net.log
    err = net.error
    for k, key in enumerate(ordered, 1):
        previous = remaining
        remaining -= groups[key].log
        err -= groups[key].error
        if direction * remaining + err <= 0 and lower_before > 0:
            pos = ordered[0 if direction == 1 else -1]
            neg = ordered[-1 if direction == 1 else 0]
            return dict(status="OK", sign=direction, total_bp=bp(net.log),
                        largest_positive=pos if sign(groups[pos]) == 1 else "",
                        largest_negative=neg if sign(groups[neg]) == -1 else "",
                        largest_abs=absolute[0], largest_abs_bp=bp(largest.log),
                        sum_abs_bp=bp(denom), largest_abs_share=format(share_low, ".12f"),
                        minimum=k, keys=ordered[:k], previous_remainder_bp=bp(previous),
                        before_directed_lower_ticks=str(lower_before),
                        removed_bp=bp(net.log - remaining), remainder_bp=bp(remaining),
                        after_directed_upper_ticks=str(direction * remaining + err))
        lower_before -= lower[k - 1]
    return dict(status="UNKNOWN", reason="SIGN_BOUNDARY")


def minimal_sets(groups, info):
    """Все подмножества мощности k, достаточно сильные для снятия исходного знака"""
    if info["status"] != "OK":
        return
    direction, k = info["sign"], info["minimum"]
    ordered = sorted(groups, key=lambda x: (-direction * groups[x].log, x))
    signed = [direction * groups[x].log for x in ordered]
    net = total(groups.values())

    def visit(first, left, chosen, remaining, error):
        if not left:
            if remaining <= error:
                status = "OK" if remaining + error <= 0 else "UNKNOWN"
                yield dict(keys=" ".join(chosen), remainder_bp=bp(direction * remaining),
                           status=status, remainder_ticks=str(direction * remaining),
                           error_ticks=str(error))
            return
        for i in range(first, len(ordered) - left + 1):
            # Верхняя оценка вклада любого продолжения с первым индексом >= i
            if remaining - sum(signed[i:i+left]) > error:
                break
            key = ordered[i]
            yield from visit(i+1, left-1, chosen + (key,), remaining-signed[i],
                             error-groups[key].error)

    yield from visit(0, k, (), direction * net.log, net.error)
