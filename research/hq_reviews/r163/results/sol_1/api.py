"""Оплата и внешние границы роста владельцев H и M в SYM"""

from dataclasses import dataclass
from math import exp, expm1, fsum, isfinite, log, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r163 import feed


BOOKS = ("H", "M")


def _need(v, entry, fee, price, rho):
    return v * max(0.0, feed.demand(entry, fee, price, rho))


def _ordinary_needs(rows, fee, k):
    entries = [row["books"][book] for row in rows for book in BOOKS]
    prices = feed.SYM if k else (feed.BASE,)
    for entry in entries:
        base = entry["points"][fee, feed.BASE]["A"]
        hot = entry["points"][fee, feed.HOT]["A"]
        feed.require(0 < hot <= base <= 1 and 0 < entry["base"][fee] < float("inf"), "Масштаб счета")
    return {
        rho: max(_need(e["base"][fee], e, fee, price, rho) for e in entries for price in prices)
        for rho in feed.GRID
    }


def _owner_difference(u, d, log_m):
    """Логарифм отношения капиталов владельцев после одинакового размещения"""
    if u == 0:
        return 0.0
    if u == 100:
        return d
    share = u / 100
    m = exp(log_m)
    w = share * m / (1 - share + share * m)
    return log1p(w * expm1(d))


@dataclass(frozen=True)
class _Range:
    d_low: float
    d_high: float
    m_low: float
    m_high: float

    def owner(self, u):
        m_bottom = self.m_low if self.d_low >= 0 else self.m_high
        m_top = self.m_high if self.d_high >= 0 else self.m_low
        return _owner_difference(u, self.d_low, m_bottom), _owner_difference(u, self.d_high, m_top)


def _terminal_range(rows, fee, k, low_dates):
    high_dates = feed.old.calendar(rows, "HM", fee, feed.HOT, k, "high")
    d_low = feed.old.gap(rows, "HM", fee, feed.HOT, low_dates)
    d_high = feed.old.gap(rows, "HM", fee, feed.HOT, high_dates)
    costs = [row["books"]["M"]["points"][fee, feed.HOT]["z"] for row in rows]
    worst = sorted(range(len(costs)), key=costs.__getitem__)[:k]
    worst = tuple(i for i in worst if costs[i] < 0)
    m_low = fsum(feed.old.logs(rows, "M", fee, feed.HOT, worst))
    m_high = fsum(feed.old.logs(rows, "M", fee, feed.HOT))
    feed.require(all(isfinite(x) for x in (d_low, d_high, m_low, m_high))
                 and d_low <= d_high and m_low <= m_high, "Границы роста")
    return _Range(d_low, d_high, m_low, m_high)


def _status(interval, threshold):
    if interval is None:
        return "STOP"
    low, high = interval
    if low >= threshold:
        return "AT_LEAST"
    if high < threshold:
        return "BELOW"
    return "UNRESOLVED"


def _paid_log(rows, book, fee, dates, rho, u):
    if u == 0:
        return 0.0
    last = None
    for v, entry, price in feed.steps(rows, book, fee, dates):
        if not feed.funded(_need(v, entry, fee, price, rho), u):
            return None
        last = v, entry, price
    v, entry, price = last
    return log(v * entry["points"][fee, price]["A"] * entry["G"])


def _path_grid(rows, fee, dates, rho, outer, thresholds):
    funded, hurdle, small_hurdle = [], [], []
    for u in feed.GRID:
        h = _paid_log(rows, "H", fee, dates, rho, u)
        m = _paid_log(rows, "M", fee, dates, rho, u) if h is not None else None
        paid = h is not None and m is not None
        interval = None
        if paid:
            d = _owner_difference(u, h - m, m)
            interval = (d, d)
        if outer[u] is not None:
            lo, hi = outer[u]
            feed.require(paid and lo - feed.EPS <= d <= hi + feed.EPS, "Путь вне общей гарантии")
        funded.append(paid)
        hurdle.append(_status(interval, thresholds[0]))
        small_hurdle.append(_status(interval, thresholds[1]))
    return dict(funded=funded, hurdle=hurdle, small_hurdle=small_hurdle)


def _study(rows, *, paths):
    rows = tuple(rows)
    feed.require(bool(rows), "Календарь")
    k = min(feed.K, len(rows))
    thresholds = len(rows) * feed.old.DELTA, len(rows) * log1p(0.001) / 12
    result, diagnostics = {}, {}
    for fee in feed.FEES:
        needs = _ordinary_needs(rows, fee, k)
        flags = {rho: [feed.funded(need, u) for u in feed.GRID] for rho, need in needs.items()}
        low_dates = (
            feed.hm_dates(rows, fee) if k == feed.K
            else feed.old.calendar(rows, "HM", fee, feed.HOT, k)
        )
        terminal = _terminal_range(rows, fee, k, low_dates)
        common, extra = {}, {}
        for rho in feed.GRID:
            sym = flags[rho]
            outer = {u: terminal.owner(u) if financed else None
                     for u, financed in zip(feed.GRID, sym, strict=True)}
            common[str(rho)] = {
                "sym": sym,
                "hurdle": [_status(v, thresholds[0]) for v in outer.values()],
            }
            if paths:
                extra[str(rho)] = {
                    "small_hurdle": [_status(v, thresholds[1]) for v in outer.values()],
                    "base": _path_grid(rows, fee, (), rho, outer, thresholds),
                    "low": _path_grid(rows, fee, low_dates, rho, outer, thresholds),
                }
        result[str(fee)] = {"HM": common}
        if paths:
            diagnostics[str(fee)] = {"HM": extra}
    return result, diagnostics


def growth(rows):
    """Вернуть гарантию оплаты и статус порога 0,5% для заданной сетки"""
    return _study(rows, paths=False)[0]
