"""R209. Граница сохранения строгого знака без ограничений кассы"""

from fractions import Fraction
from heapq import merge
from itertools import groupby
from operator import itemgetter
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r209 import feed


def _adverse(c):
    """Только группы, в которых сдвиг сокращает направленную разность"""
    active = {}
    for key, g in c["groups"].items():
        value = c["direction"] * feed.coefficient(c, g)
        if value > 0 and g["cap"]:
            active[key] = (g, value)
    return active


def _margin(initial, active, bp):
    return initial - sum(value * feed.ticks(g, bp) for g, value in active.values())


def _events(g, value):
    for tick in range(1, g["cap"] + 1):
        yield Fraction(10_000 * tick, g["p"]), value


def _first(initial, active):
    """Слияние возрастающих последовательностей шагов без хранения всей сетки"""
    events = merge(*(_events(g, v) for g, v in active.values()))
    before = initial
    for bp, batch in groupby(events, key=itemgetter(0)):
        after = before - sum(value for _, value in batch)
        if after <= 0:
            return bp, before, after
        before = after
    raise ValueError("STOP недостижимая граница")


def frontier(c) -> dict:
    """Первое касание или пересечение нуля, деньги в миллионных USD"""
    result: dict = dict(status="UNKNOWN", threshold_bp=None, margin_before=None,
                        margin_at=None, margin_floor=None, steps={},
                        levels={str(bp): None for bp in feed.LEVELS})
    delta = c["delta"]
    if not delta:
        return result
    feed.require(c["direction"] == (1 if delta > 0 else -1), "знак")
    for g in c["groups"].values():
        if g["p"] is None or g["cap"] is None:
            return result
        feed.require(type(g["p"]) is int and g["p"] > 0
                     and type(g["cap"]) is int and g["cap"] >= 0, "цена или предел")
        if "limits" in g:
            limits = g["limits"]
            if None in limits.values():
                return result
            feed.require(limits.keys() == g["qty"].keys() and
                         min(g["d"] * (x - g["p"]) for x in limits.values()) == g["cap"],
                         "общий предел")

    initial = abs(delta)
    active = _adverse(c)
    result["levels"] = {str(b): _margin(initial, active, b) for b in feed.LEVELS}
    floor = initial - sum(v * g["cap"] for g, v in active.values())
    result["margin_floor"] = floor
    if floor > 0:
        result.update(status="NO_CROSS", steps={k: g["cap"] for k, (g, _) in active.items()})
    else:
        bp, before, after = _first(initial, active)
        steps = {k: t for k, (g, _) in active.items() if (t := feed.ticks(g, bp))}
        result.update(status="CROSS", threshold_bp=str(bp), steps=steps,
                      margin_before=before, margin_at=after)

    spent = sum(active[k][1] * t for k, t in result["steps"].items())
    target = floor if floor > 0 else result["margin_at"]
    feed.require(initial - spent == target, "свидетель границы")
    return result


def _continuous(initial, active):
    """Первая ставка без округления шагов при прежних общих лимитах"""
    slope = sum(v * g["p"] for g, v in active.values())
    remaining = initial
    limits = sorted((Fraction(10_000 * g["cap"], g["p"]), v * g["p"], v * g["cap"])
                    for g, v in active.values())
    for end, weight, cost in limits:
        root = Fraction(10_000 * remaining, slope)
        if root <= end:
            return root
        remaining -= cost
        slope -= weight
    return None


def _summary(c, result):
    if result["status"] == "UNKNOWN":
        return dict(delta=c["delta"], sign_at_10="UNKNOWN")
    margin = result["levels"]["10"]
    initial = abs(c["delta"])
    active = _adverse(c)
    root = _continuous(initial, active)
    summary: dict = dict(delta=c["delta"], sign_at_10="PASS" if margin > 0 else "FAIL",
                         adverse_cost_at_10=initial - margin,
                         continuous_bp=None if root is None else str(root))
    if root is None:
        feed.require(result["status"] == "NO_CROSS", "нет порога")
        return summary
    bp = Fraction(result["threshold_bp"])
    feed.require(root <= bp, "непрерывная оценка")
    summary.update(
        rounding_bp=str(bp - root),
        discrete_margin_at_continuous=_margin(initial, active, root),
        groups_at_threshold=sum(
            Fraction(10_000 * t, active[k][0]["p"]) == bp
            for k, t in result["steps"].items()
        ),
    )
    return summary


def study() -> dict:
    cases, summary = {}, {}
    for c in feed.cases():
        key = c["id"]
        cases[key] = frontier(c)
        summary[key] = _summary(c, cases[key])
    feed.require(len(cases) == len(feed.PAIRS) * len(feed.WINDOWS), "набор сравнений")
    return dict(cases=cases, summary=summary)
