"""Парный рост независимых годовых стартов. Ветвления только по точным дробям"""

from decimal import Context, Decimal
from fractions import Fraction as Q
from math import prod

YEARS = ("2019", "2020", "2021")
PAIRS = ("B-M", "B-H", "H-M")
REF = Q(201, 200)


def compare(x, y):
    return int(x > y) - int(x < y)


def ln_bounds(value):
    """Внешние границы логарифма точной дроби в б.п."""
    if value <= 0:
        raise ValueError("STOP NONPOSITIVE_RATIO")
    ctx = Context(prec=70)

    def enclose(z):
        if z == 1:
            return Q(0), Q(0)
        x = ctx.ln(Decimal(z))
        return Q(ctx.next_minus(x)), Q(ctx.next_plus(x))

    a, b = enclose(value.numerator), enclose(value.denominator)
    return 10_000 * (a[0] - b[1]), 10_000 * (a[1] - b[0])


def log_bp(ratio, divisor=1):
    lo, hi = ln_bounds(ratio)
    rounded = format((lo + hi) / (2 * divisor), ".15f")
    if max(abs(Q(rounded) - z / divisor) for z in (lo, hi)) > Q(1, 10**15):
        raise ArithmeticError("UNKNOWN LOG_PRECISION")
    return rounded


def usd(value):
    text = format(value, ".10f")
    if Q(text) != value:
        raise ArithmeticError("STOP USD_PRECISION")
    return text.rstrip("0").rstrip(".")


def flags(value, count=1) -> dict:
    """Для среднего логарифма value используется лишь как основание точного сравнения"""
    return dict(sign=compare(value, 1), ge_ref=value >= REF**count,
                le_negative_ref=1 / value >= REF**count,
                abs_ge_ref=max(value, 1/value) >= REF**count)


def segment(nav, pair, start, end) -> dict:
    x, y = pair.split("-")
    x0, x1 = nav[x][start], nav[x][end]
    y0, y1 = nav[y][start], nav[y][end]
    if min(x0, x1, y0, y1) <= 0:
        raise ValueError("STOP NONPOSITIVE_NAV")
    a, b = Q(x1, x0), Q(y1, y0)
    ratio = a / b
    return dict(start=start, end=end, x_start_usd=usd(x0), x_end_usd=usd(x1),
                y_start_usd=usd(y0), y_end_usd=usd(y1), x_factor=a, y_factor=b,
                ratio=ratio, gap_change_usd=usd((x1-x0)-(y1-y0)), log_gap_bp=log_bp(ratio))


def statistics(data, pair):
    """Вес каждого из оставшихся стартов одинаков, капитал никуда не переносится"""
    if set(data) != set(YEARS):
        return [dict(pair=pair, omitted="NONE", status="UNKNOWN", reason="INCOMPLETE_YEARS")]
    rows = []
    ratios = {y: data[y]["ratio"] for y in YEARS}
    overall = prod(ratios.values())
    for omitted in ("NONE", *YEARS):
        used = [y for y in YEARS if y != omitted]
        n = len(used)
        values = [ratios[y] for y in used]
        # Степенное сравнение геометрического среднего, не траектория капитала
        joint = prod(values)
        avg = sum(values) / n
        pooled = sum(data[y]["x_factor"] for y in used) / sum(data[y]["y_factor"] for y in used)
        mean = log_bp(joint, n)
        jensen = log_bp(avg**n / joint, n)
        if avg**n < joint or (avg**n == joint) != (len(set(values)) == 1):
            raise ArithmeticError("STOP AM_GM")
        rows.append(dict(pair=pair, omitted=omitted, status="OK", reason="",
                         included=" ".join(used), weight=str(Q(1, n)), mean_log_bp=mean,
                         **flags(joint, n), min_log_bp=log_bp(min(values)),
                         max_log_bp=log_bp(max(values)), spread_bp=log_bp(max(values) / min(values)),
                         change_from_three_bp=log_bp(joint**3 / overall**n, 3*n),
                         mean_ratio=avg, log_mean_ratio_bp=log_bp(avg), jensen_gap_bp=jensen,
                         log_ratio_of_mean_factors_bp=log_bp(pooled),
                         positive=sum(v > 1 for v in values), above_or_at_ref=sum(v >= REF for v in values),
                         strongest=" ".join(y for y in used if ratios[y] == max(values)),
                         weakest=" ".join(y for y in used if ratios[y] == min(values))))
    return rows
