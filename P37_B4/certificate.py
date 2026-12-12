"""P37-B4. A complete immutable list of (priority key, L, U), smaller key first."""
from fractions import Fraction as Q
from typing import NamedTuple

EPS = Q(1, 10**9)


class Result(NamedTuple):
    lower: int | None   # index on all lower endpoints. None is the S flag.
    lift: int | None    # if present, set only this coordinate to its U
    reason: str

    @property
    def stable(self):
        return self.lift is None


def certify(rows, *, complete, e=EPS):
    """Two reads. Keys are fixed, exact, unique and totally ordered, e.g. (-T,R,lots).
    Negative results are witnesses ONLY on the full product of closed intervals.
    """
    if not complete:
        raise ValueError("Incomplete list: no certificate")
    if not isinstance(e, (int, Q)) or e <= 0:
        raise ValueError("Positive exact threshold required")
    top, high, second = None, None, None
    n = 0
    for i, (_, lo, hi) in enumerate(rows):
        if not isinstance(lo, (int, Q)) or not isinstance(hi, (int, Q)) or lo > hi:
            raise ValueError("Invalid exact interval")
        n += 1
        top = lo if top is None else max(top, lo)
        item = hi, i
        if high is None or hi > high[0]:
            high, second = item, high
        elif second is None or hi > second[0]:
            second = item  # retain ties at different IDs
    if not n or top <= e:
        if n and high[0] > e:
            return Result(None, high[1], "admission")
        return Result(None, None, "always_S")

    w = best = None
    seen = 0
    for i, (key, lo, hi) in enumerate(rows):
        seen += 1
        if lo > e and top-lo <= e and (w is None or key < w[0]):
            w = key, i, lo
        if hi > e and top-hi <= e and (best is None or key < best[0]):
            best = key, i
    if seen != n or w is None or best is None:
        raise ValueError("Rows must be re-iterable and unchanged")
    if best[0] < w[0]:
        return Result(w[1], best[1], "priority")
    rival = high if high[1] != w[1] else second
    if rival and rival[0]-w[2] > e:
        return Result(w[1], rival[1], "band")
    return Result(w[1], None, "always_w")


def masked(d):
    """Signed contributions in ascending security ID order. None = cancel nothing."""
    peak = max(d, default=0)
    return sum(d)-max(0, peak), (d.index(peak) if peak > 0 else None)


def score_bounds(delta, values):
    """Exact marginal range for a product of per-name intervals, enclosure otherwise."""
    lows, highs = [], []
    for k, (a, b) in zip(delta, values, strict=True):
        if a > b:
            raise ValueError("Empty interval")
        lows.append(k*(a if k >= 0 else b))
        highs.append(k*(b if k >= 0 else a))
    return masked(lows)[0], masked(highs)[0]
