"""Фильтрация сводок до записи на диск"""

from collections import Counter
from fractions import Fraction
from itertools import combinations, product
from math import fsum, log
from typing import NamedTuple

from r162 import feed
from r162.results.sol_4.api import _analysis

OLD_SLIPS = (0, 1, 5, 10, 25, 50, 100)
MIN_MONTHS = 5
TRIANGLE = ("HM", "HB", "BM")


class Estimate(NamedTuple):
    level: tuple
    delta: tuple
    signature: tuple


def _supported(values, *, identity=False):
    support = 0
    nonzero = False
    for value in values:
        nonzero |= value != 0
        if abs(value) > feed.EPS:
            support += 1
            if support >= MIN_MONTHS:
                return True
    return identity and not nonzero


def _safe_difference(left, right):
    return _supported((a - b for a, b in zip(left, right, strict=True)), identity=True)


def _rank(patterns):
    basis = []
    for pattern in patterns:
        row = tuple(map(Fraction, pattern))
        for pivot, vector in basis:
            factor = row[pivot]
            if factor:
                row = tuple(a - factor * b for a, b in zip(row, vector, strict=True))
        pivot = next((i for i, value in enumerate(row) if value), None)
        if pivot is not None:
            basis.append((pivot, tuple(value / row[pivot] for value in row)))
    return len(basis)


def _atoms_supported(values, calendars):
    # Редкая часть восстанавливается, если после ее удаления падает ранг
    # индикаторов публикуемых календарей вместе с общим календарем
    groups = Counter(
        (1, *(int(i in dates) for dates in calendars))
        for i, value in enumerate(values) if abs(value) > feed.EPS
    )
    rare = tuple(p for p, n in groups.items() if n < MIN_MONTHS)
    if not rare:
        return True
    rank = _rank(groups)
    for count in range(1, min(len(rare), MIN_MONTHS - 1) + 1):
        for removed in combinations(rare, count):
            if sum(groups[p] for p in removed) < MIN_MONTHS:
                if _rank(p for p in groups if p not in removed) < rank:
                    return False
    return True

def _estimate(rows, pair, fee, slip, dates):
    left, right = pair
    level = tuple(
        a - b for a, b in zip(feed.logs(rows, left, fee, slip, dates),
                              feed.logs(rows, right, fee, slip, dates), strict=True)
    )
    chosen = frozenset(dates)
    delta = tuple(
        x if i in chosen else 0.0
        for i, x in enumerate(feed.effects(rows, pair, fee, slip))
    )
    return Estimate(level, delta, (fee, slip, dates))


def _anchors(rows, pair):
    dates = tuple(range(len(rows)))
    left, right = pair
    no_cost = tuple(log(r["books"][left]["G"]) - log(r["books"][right]["G"]) for r in rows)
    return [
        Estimate(no_cost, (0.0,) * len(rows), (0, 0, dates)),
        *(_estimate(rows, pair, 3, slip, dates) for slip in OLD_SLIPS),
    ]


def _triangles_safe(candidate, pair, admitted):
    if pair not in TRIANGLE:
        return True
    choices = ([candidate] if name == pair else admitted[name] for name in TRIANGLE)
    for hm, hb, bm in product(*choices):
        if hm.signature == hb.signature == bm.signature:
            continue
        for key in ("level", "delta"):
            terms = zip(getattr(hm, key), getattr(hb, key), getattr(bm, key), strict=True)
            if not _supported((a - b - c for a, b, c in terms), identity=True):
                return False
    return True


def _public_grid(rows, raw, schedules):
    admitted = {pair: _anchors(rows, pair) for pair in feed.PAIRS}
    public = {}
    for fee, slip in feed.GRID:
        key = f"{fee}/{slip}"
        public[key] = {}
        for pair in feed.PAIRS:
            public[key][pair] = {}
            accepted_calendars = []
            effects = feed.effects(rows, pair, fee, slip)
            base = _estimate(rows, pair, fee, 0, ())
            for name, value in raw[key][pair].items():
                rate, dates = schedules[key][pair][name]
                candidate = _estimate(rows, pair, fee, rate, dates)
                prior = [base, *(p for entries in admitted.values() for p in entries)]
                calendars = accepted_calendars
                if name != "uniform":
                    calendars = [*accepted_calendars, frozenset(dates)]
                safe = (
                    _supported(candidate.level)
                    and _supported(candidate.delta)
                    and _atoms_supported(effects, calendars)
                    and all(
                        _safe_difference(candidate.level, p.level)
                        and _safe_difference(candidate.delta, p.delta)
                        for p in prior
                    )
                    and _triangles_safe(candidate, pair, admitted)
                )
                public[key][pair][name] = value if safe else None
                if safe:
                    admitted[pair].append(candidate)
                    accepted_calendars = calendars
    return public


def _cost_series(rows, book, fee, slip, dates):
    active = set(dates)
    nav = feed.START
    fees, slips, turns = [], [], []
    for i, row in enumerate(rows):
        b = row["books"][book]
        p = b["points"][fee, slip if i in active else 0]
        fees.append(nav * p["fee"])
        slips.append(nav * p["slip"])
        turns.append(nav * (p["buys"] + p["sells"]))
        nav *= p["A"] * b["G"]
    total = tuple(a + b for a, b in zip(fees, slips, strict=True))
    return dict(fee=tuple(fees), slip=tuple(slips), turnover=tuple(turns), total=total)


def _in_opening_capital(costs):
    return {name: tuple(v / feed.START for v in vector) for name, vector in costs.items()}


def _expenses(rows, schedules):
    all_dates = tuple(range(len(rows)))
    known = [
        _in_opening_capital(_cost_series(rows, book, 3, slip, all_dates))
        for book in "HM" for slip in OLD_SLIPS
    ]
    result = {}
    for mode in ("exact_low", "uniform"):
        slip, dates = schedules["3/10"]["HM"][mode]
        result[mode] = {}
        for book in "HM":
            costs = _cost_series(rows, book, 3, slip, dates)
            portions = _in_opening_capital(costs)
            # Цена, взвешенная по обороту, вместе с ценовой потерей восстанавливает оборот
            safe = (
                all(
                    _supported(vector)
                    and all(_safe_difference(vector, prior[name]) for prior in known)
                    for name, vector in portions.items()
                )
                and _supported((fee - 0.0003 * turn for fee, turn in
                                zip(portions["fee"], portions["turnover"], strict=True)), identity=True)
                and (mode == "uniform" or _atoms_supported(portions["turnover"], (set(dates),)))
            )
            result[mode][book] = dict(fee_usd=None, slip_usd=None, weighted_bp=None)
            if safe:
                total_slip = fsum(costs["slip"])
                result[mode][book] = dict(
                    fee_usd=fsum(costs["fee"]),
                    slip_usd=total_slip,
                    weighted_bp=10_000 * total_slip / fsum(costs["turnover"]),
                )
                known.append(portions)
    return result

def _sign(value):
    return int(value > feed.TIE) - int(value < -feed.TIE)


def report(rows):
    raw, schedules = _analysis(rows)
    result = _public_grid(rows, raw, schedules)
    signs = {
        key: {pair: {name: _sign(value) for name, value in modes.items()}
              for pair, modes in pairs.items()}
        for key, pairs in raw.items()
    }
    return {
        "status": "OK",
        "result": result,
        "signs": signs,
        "expenses": _expenses(rows, schedules),
    }
