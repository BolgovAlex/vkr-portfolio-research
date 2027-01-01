"""R202. Точная потеря по защищенной цене и оценке остатка через полчаса"""

from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r202 import feed


def _quantities(c):
    """Концы линейных участков на целой сетке, без будущей цены"""
    start, cap = c["q0"], c["cap"]
    low, end, high = c["lo"], c["visible_hi"], c["hi"]
    feed.require(
        0 <= start <= low <= end <= c["q10"] <= c["shares"]
        and end <= high <= c["shares"],
        "порядок количеств",
    )
    knots = {low, end}
    ticks = 0
    for m, total, lower, upper in c["blocks"]:
        feed.require(
            m > 0 and 1 <= lower <= upper and m * lower <= total <= m * upper,
            "сумма блока",
        )
        accepted = min(upper, cap)
        rejected = max(lower, cap + 1)
        # Пересечения прямых для наименьшей и наибольшей сумм расстояний
        for num, den in ((m * upper - total, upper - lower),
                         (m * rejected - total, rejected - accepted)):
            if den > 0 and 0 <= num <= m * den:
                knots.add(start + num // den)
                knots.add(start - (-num // den))
        start += m
        ticks += total
        knots.add(start)
    feed.require(
        start == c["q10"]
        and c["g0"] + (start - c["q0"]) * c["p0"] + c["d"] * ticks == c["g10"],
        "итог блоков",
    )
    # При наличии продолжения его прямые начинаются в (q10, g10)
    return sorted({q for q in knots if low <= q <= end} | {high})


def _extremes(points):
    # При совпадении потери оба свидетеля выбираются по возрастанию q, затем G
    return min(points), min(points, key=lambda x: (-x[0], x[1], x[2]))


def envelope(c, next_mid2):
    """Границы в б.п. от всего заказа, валовая сумма свидетеля в центах"""
    if next_mid2 is None:
        return {
            "panel": "NO_MARK", "lo_bp": None, "hi_bp": None, "status": None,
            "min_at": None, "max_at": None, "endpoint_lo_bp": None,
            "endpoint_hi_bp": None, "endpoint_status": None,
        }
    feed.require(type(next_mid2) is int and next_mid2 > 0, "отметка")
    feed.require(
        (c["side"], c["d"]) in (("BUY", 1), ("SELL", -1))
        and c["mid2"] > 0 and c["p0"] > 0 and c["safe"] > 0
        and c["safe"] == c["p0"] + c["d"] * c["cap"]
        and c["arrival_ns"] == c["signal_ns"] + c["delay_ms"] * 1_000_000,
        "сторона, цена или время",
    )
    points = []
    for q in _quantities(c):
        for gross in set(feed.sections(c, q)):
            loss = feed.bp(c, feed.cost(c, q, gross, next_mid2))
            points.append((loss, q, gross))
    lo, hi = _extremes(points)
    first, last = _extremes([p for p in points if p[1] in (c["lo"], c["hi"])])
    return {
        "panel": "PAIRED",
        "lo_bp": str(lo[0]),
        "hi_bp": str(hi[0]),
        "status": feed.status(lo[0], hi[0]),
        "min_at": {"q": lo[1], "gross": lo[2]},
        "max_at": {"q": hi[1], "gross": hi[2]},
        "endpoint_lo_bp": str(first[0]),
        "endpoint_hi_bp": str(last[0]),
        "endpoint_status": feed.status(first[0], last[0]),
    }


def _summary(rows):
    paired = [r for r in rows if r["panel"] == "PAIRED"]
    missed_lo = missed_hi = missed_any = changed = 0
    for r in paired:
        left = Fraction(r["lo_bp"]) < Fraction(r["endpoint_lo_bp"])
        right = Fraction(r["hi_bp"]) > Fraction(r["endpoint_hi_bp"])
        missed_lo += left
        missed_hi += right
        missed_any += left or right
        changed += r["status"] != r["endpoint_status"]
    result = {
        "paired": len(paired), "no_mark": len(rows) - len(paired),
        "missed_min": missed_lo, "missed_max": missed_hi,
        "missed_any": missed_any, "changed_status": changed,
    }
    for key in ("status", "endpoint_status"):
        counts = Counter(r[key] for r in paired)
        result[key] = {s: counts[s] for s in (feed.PASS, feed.FAIL, feed.UNKNOWN)}
    return result


def study():
    arrivals = list(feed.cases())
    marks = feed.marks()
    results = {}
    sizes, delays = defaultdict(list), defaultdict(list)
    for c in arrivals:
        r = envelope(c, marks[c["signal_id"]])
        results[c["id"]] = r
        sizes[str(c["shares"])].append(r)
        delays[str(c["delay_ms"])].append(r)
    return {
        "cases": results,
        "summary": {
            "overall": _summary(results.values()),
            "by_size": {k: _summary(v) for k, v in sizes.items()},
            "by_delay_ms": {k: _summary(v) for k, v in delays.items()},
        },
    }
