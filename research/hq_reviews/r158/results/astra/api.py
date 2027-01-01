"""Счетчики общей границы на заданном отрезке R136"""

from r158 import feed


TOL = 1e-14


def _chord(d):
    """Достаточная доля, d - прогноз полного перехода минус экономный"""
    return 0.0 if d <= feed.DELTA else 1.0 - feed.DELTA / d


def frontier(rows) -> dict:
    """Все календарные пробы, без чтения исходов и без выбора новых целей"""
    optional = floor = boosted = chord = failures = 0
    for s in rows:
        turn = s["turn"]
        ty = feed.line.turnover(s["c"], s["e"], s["y"])
        span = turn["full"] - ty
        joint = s["lambdas"]["joint"]
        required = max(_chord(-feed.gain(s["ratios"][m], 0)) for m in feed.MODELS)
        optional += span > feed.EPS
        floor += span > feed.EPS and required == 0
        boosted += turn["joint"] - turn["hist"] > feed.EPS
        chord += ty + required * span - turn["joint"] > feed.EPS
        failures += any(feed.gain(s["ratios"][m], joint) < -feed.DELTA - TOL
                        for m in feed.MODELS)
    return dict(optional=optional, floor=floor, boosted=boosted, chord=chord, failures=failures)
