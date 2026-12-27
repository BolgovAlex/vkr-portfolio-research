"""Точные границы оборота при ошибке предторгового капитала"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction as F
from math import gcd, isqrt, lcm


THRESHOLD = F(25)
REFERENCE_RADIUS = F(1, 10)
ISOLATION_WIDTH = F(1, 2**48)
LINKS = ("independent", "common", "by_date")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))


@dataclass(frozen=True)
class Batch:
    year: str
    model: str
    signal: str
    execution: str
    gross: F
    proxy: F
    fixed: bool

    @property
    def turnover_pct(self) -> F:
        return 100 * self.gross / self.proxy


def group_for(batch: Batch, link: str) -> str | None:
    if batch.fixed:
        return None
    if link == "independent":
        return f"{batch.model}/{batch.execution}"
    if link == "common":
        return "all_unknown"
    if link == "by_date":
        return batch.execution
    raise ValueError(f"Неизвестная связь ошибок {link}")


@dataclass(frozen=True)
class Envelope:
    fixed_pp: F
    positive_pp: F
    negative_pp: F
    groups: dict[str, F]

    def bounds(self, error: F) -> tuple[F, F]:
        if not 0 <= error < 1:
            raise ValueError("Радиус ошибки вне интервала [0, 1)")
        c, p, n = self.fixed_pp, self.positive_pp, self.negative_pp
        return c + p / (1 + error) - n / (1 - error), c + p / (1 - error) - n / (1 + error)

    def limit(self, side: str) -> F | None:
        """None означает неограниченную границу в указанную сторону"""
        c, p, n = self.fixed_pp, self.positive_pp, self.negative_pp
        if side == "lower":
            return None if n else c + p / 2
        return None if p else c - n / 2


def envelope(terms: Sequence[tuple[Batch, int]], link: str) -> Envelope:
    fixed = F()
    groups: dict[str, F] = {}
    for batch, sign in terms:
        coefficient = sign * batch.turnover_pct
        group = group_for(batch, link)
        if group is None:
            fixed += coefficient
        else:
            groups[group] = groups.get(group, F()) + coefficient
    positive = sum((v for v in groups.values() if v > 0), F())
    negative = -sum((v for v in groups.values() if v < 0), F())
    return Envelope(fixed, positive, negative, groups)


def at_bound(box: Envelope, error: F, side: str) -> F:
    lower, upper = box.bounds(error)
    return lower if side == "lower" else upper


def coefficients(box: Envelope, side: str, threshold: F) -> tuple[int, int, int]:
    c, p, n = box.fixed_pp - threshold, box.positive_pp, box.negative_pp
    values = (-c, -(p + n) if side == "lower" else p + n, c + p - n)
    scale = lcm(*(value.denominator for value in values))
    a, b, d = (int(value * scale) for value in values)
    factor = gcd(a, b, d) or 1
    return a // factor, b // factor, d // factor


def polynomial(poly: tuple[int, int, int], point: F) -> F:
    a, b, c = poly
    return (a * point + b) * point + c


def rational_root(poly: tuple[int, int, int]) -> F | None:
    a, b, c = poly
    if a == 0:
        return F(-c, b) if b else None
    discriminant = b * b - 4 * a * c
    if discriminant >= 0:
        root = isqrt(discriminant)
        if root * root == discriminant:
            candidates = (F(-b - root, 2 * a), F(-b + root, 2 * a))
            return next((point for point in candidates if 0 < point < 1), None)
    return None


def isolate(poly: tuple[int, int, int], side: str) -> tuple[F, F]:
    exact = rational_root(poly)
    if exact is not None and 0 < exact < 1:
        return exact, exact
    low, high = F(), F(1)
    initial_sign = 1 if side == "lower" else -1
    while high == 1 or high - low > ISOLATION_WIDTH:
        mid = (low + high) / 2
        value = polynomial(poly, mid)
        if value == 0:
            return mid, mid
        if initial_sign * value > 0:
            low = mid
        else:
            high = mid
    return low, high


@dataclass(frozen=True)
class Contact:
    side: str
    lower: F | None
    upper: F | None
    poly: tuple[int, int, int]
    strict_possible: bool


def contact(box: Envelope, threshold: F = THRESHOLD) -> Contact:
    baseline = at_bound(box, F(), "lower")
    side = "lower" if baseline > threshold else "upper"
    poly = coefficients(box, side, threshold)
    if baseline == threshold:
        return Contact(side, F(), F(), poly, box.positive_pp + box.negative_pp > 0)
    limit = box.limit(side)
    if limit is not None and (limit >= threshold if side == "lower" else limit <= threshold):
        return Contact(side, None, None, poly, False)
    lo, hi = isolate(poly, side)
    return Contact(side, lo, hi, poly, True)


def error_sign(coefficient: F, side: str) -> int:
    sign = (coefficient > 0) - (coefficient < 0)
    return sign if side == "lower" else -sign


def witness(terms: Sequence[tuple[Batch, int]], link: str, box: Envelope, error: F, side: str) -> list[dict]:
    rows = []
    for batch, sign in terms:
        group = group_for(batch, link)
        multiple = 0 if group is None else error_sign(box.groups[group], side)
        delta = multiple * error
        capital = batch.proxy * (1 + delta)
        projection = sign * batch.turnover_pct
        signed = sign * 100 * batch.gross / capital
        rows.append(dict(year=batch.year, model=batch.model, signal=batch.signal, execution=batch.execution,
                         group=group, fixed=batch.fixed, gross_usd=batch.gross, proxy_usd=batch.proxy,
                         multiplier_sign=multiple, relative_error=delta, capital_usd=capital,
                         signed_proxy_pp=projection, signed_witness_pp=signed, reduction_pp=projection - signed))
    if sum(row["signed_witness_pp"] for row in rows) != at_bound(box, error, side):
        raise ArithmeticError("Набор ошибок расходится с границей разности оборота")
    return rows
