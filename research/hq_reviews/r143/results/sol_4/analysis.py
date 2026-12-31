"""Средняя разность лог-роста и пределы фиксированных пакетов"""

from dataclasses import dataclass
from math import fsum, isfinite, log, log1p

from r143 import feed
from r143.results.sol_4.api import _debit, stress

PRICE_BPS = (0, 1, 10, 100)
MAX_SLIP = PRICE_BPS[-1] / 10_000


@dataclass(frozen=True, slots=True)
class Probe:
    buy: float
    sell: float
    hist: float
    reference: float
    capital: float
    stock: float
    largest: float

    @classmethod
    def from_row(cls, row, control):
        t = stress(row, control, 0)
        x = row["goals"]["hist"]
        return cls(
            t["extra_buy"], t["extra_sell"], t["factor"], row["g"][control],
            1 - row["fee"], fsum(x), max(x, default=0.0),
        )

    def cost(self, slip):
        return _debit(self.buy, self.sell, slip)

    def gain(self, slip):
        debit = self.cost(slip)
        if self.hist - debit <= 0 or self.reference <= 0:
            raise ValueError("STRESSED_FACTOR")
        relative = fsum((self.hist, -self.reference, -debit)) / self.reference
        if relative <= -1:
            return log(self.hist - debit) - log(self.reference)
        return log1p(relative)

    def limits(self, slip):
        scale = self.capital - self.cost(slip)
        if scale <= 0:
            raise ValueError("STRESSED_CAPITAL")
        return (
            self.largest > 0.1 * scale + feed.EPS,
            self.stock > 0.8 * scale + feed.EPS,
        )


def mean(values):
    return fsum(values) / len(values)


def gains(probes, slip):
    return tuple(p.gain(slip) for p in probes)


def break_even(probes, initial, last):
    """Граница знака средней при фиксированных номиналах"""
    if mean(initial) <= 0:
        return "NO_INITIAL_ADVANTAGE", None
    if mean(last) > 0:
        return "ABOVE_100_BPS", None
    if mean(last) == 0:
        return "FOUND", MAX_SLIP
    low, high = 0.0, MAX_SLIP
    for _ in range(50):
        mid = (low + high) / 2
        y = mean(gains(probes, mid))
        if y == 0:
            return "FOUND", mid
        if y > 0:
            low = mid
        else:
            high = mid
    return "FOUND", (low + high) / 2


def scenario(probes, control, bps, gain, initial):
    limits = tuple(p.limits(bps / 10_000) for p in probes)
    mu = mean(gain)
    return {
        "control": control, "price_bps": bps, "price_percent": bps / 100,
        "wins": sum(v > 0 for v in gain), "ties": sum(v == 0 for v in gain),
        "losses": sum(v < 0 for v in gain),
        "wins_lost": sum(a > 0 >= b for a, b in zip(initial, gain, strict=True)),
        "limit_10": sum(a for a, _ in limits),
        "limit_80": sum(b for _, b in limits),
        "limit_any": sum(a or b for a, b in limits),
        "mean_sign": (mu > 0) - (mu < 0),
        "meets_practical_threshold": mu >= feed.DELTA,
    }


def verify(probes, source, control, curves, root):
    if any(not isfinite(y) for v in curves.values() for y in v):
        raise ValueError("STRESSED_FACTOR")
    if any(p.limits(0) != (False, False) for p in probes):
        raise ValueError("BASE_LIMIT")
    for row, probe in zip(source, probes, strict=True):
        if control == "base":
            for side, actual in (("buy", probe.buy), ("sell", probe.sell)):
                if abs(actual - row["groups"][side]["moved"]) > feed.EPS:
                    raise ValueError("MOVED_CHECK")
    at = MAX_SLIP if root is None else root
    rebuilt = mean(tuple(log(p.hist - p.cost(at)) - log(p.reference) for p in probes))
    computed = mean(gains(probes, at))
    if abs(rebuilt - computed) > feed.EPS or (root is not None and abs(rebuilt) > feed.EPS):
        raise ValueError("BREAK_EVEN_CHECK")
