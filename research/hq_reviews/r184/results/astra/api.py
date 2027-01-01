"""Прогноз по истории TEST и целые цели двух вариантов Келли"""

from fractions import Fraction

from r105.results.astra import kelly
from r113 import learn
from r184 import feed


def _ranking(scores):
    ranked = learn.ranked(scores)
    return {"ranked": ranked, "score_bp": {k: str(scores[k]) for k in ranked}}


def _estimate(book):
    ctx = feed.snapshot(book)
    t = ctx["step"]
    bars = book["history"]
    marks = {bar["step"]: bar["marks"] for bar in bars}
    active = {bar["step"]: bar["active"] for bar in bars}
    current = active[t]
    feed.require(len(current) >= 8, "меньше восьми активных бумаг", "UNKNOWN")

    totals = dict.fromkeys(current, 0)
    blocks = []
    for s in range(t - 61, t - 1):
        # H использует все прошлые изменения текущих имен, B - состав на s
        labels = {
            k: learn.change(marks[s + 1][k], marks[s][k])
            for k in totals.keys() | set(active[s])
        }
        for k in current:
            totals[k] += labels[k]
        blocks.append(learn.block([
            (learn.features(marks, s, k), labels[k]) for k in active[s]
        ]))

    n = sum(block[0] for block in blocks)
    feed.require(n > 0, "нет примеров обучения", "UNKNOWN")
    model = learn.fit(blocks)
    features = {k: learn.features(marks, t, k) for k in current}
    scores = {
        "train_rows": n,
        "last_label_step": t - 1,
        "H": _ranking({k: Fraction(totals[k], len(blocks)) for k in current}),
        "B": _ranking({k: learn.predict(model, features[k]) for k in current}),
    }
    return scores, ctx, model, features


def forecast(book):
    """Полные ранги на шаге t, оценки в базисных пунктах"""
    return _estimate(book)[0]


def target(ctx, selected):
    """Целые количества восьми имен по отметкам сигнала, до ограничений подачи"""
    feed.exact(ctx, ("step", "cash", "old", "claims", "marks", "nav"))
    t, marks = ctx["step"], ctx["marks"]
    feed.check_bar({"step": t, "active": selected, "marks": marks}, t)
    nav = feed.check_state(t, ctx["cash"], ctx["old"], ctx["claims"], marks)
    feed.require(feed.integer(ctx["nav"], 1) == nav, "баланс NAV")
    return kelly.target(ctx["nav"], ctx["old"], ctx["marks"], tuple(selected))


def _plan(ctx, selected):
    goal = target(ctx, selected)
    old = ctx["old"]
    delta = {k: goal.get(k, 0) - old.get(k, 0) for k in sorted(goal.keys() | old.keys())}
    result = {"target": goal, "delta": delta}
    for side, sign in (("buy", 1), ("sell", -1)):
        qty = {k: abs(q) for k, q in delta.items() if sign * q > 0}
        result[side] = {
            "shares": sum(qty.values()),
            "micro": sum(q * ctx["marks"][k] * feed.CENT for k, q in qty.items()),
        }
    result["turnover"] = {
        unit: result["buy"][unit] + result["sell"][unit] for unit in ("shares", "micro")
    }
    return result


def study():
    """Один общий прогноз для сравнения целей и объяснения разбиений B"""
    scores, ctx, model, features = _estimate(feed.initial())
    start, trees = model
    selected = {name: scores[name]["ranked"][:8] for name in ("H", "B")}
    h, b = set(selected["H"]), set(selected["B"])
    return {
        "step": ctx["step"],
        "nav_micro": ctx["nav"],
        "forecast": scores,
        "common": sorted(h & b),
        "only_H": sorted(h - b),
        "only_B": sorted(b - h),
        "B_start_bp": str(start),
        "B_trees": [
            {
                "lag": lag,
                "cut_bp": cut,
                "left_rows": count,
                "left_add_bp": str(left / 2),
                "right_add_bp": str(right / 2),
                "left_now": sorted(k for k, x in features.items() if x[lag] <= cut),
            }
            for lag, cut, count, left, right in trees
        ],
        "plans": {name: _plan(ctx, keys) for name, keys in selected.items()},
    }
