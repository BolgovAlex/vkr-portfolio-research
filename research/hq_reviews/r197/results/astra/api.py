"""Второй порядок на равновесных конечных суммах R197"""

from datetime import date
from fractions import Fraction as Q

from r197 import feed


def _check(group, a, b):
    if group is None or a is None or b is None:
        raise ValueError("UNKNOWN вход")
    feed.require(type(group) is tuple, "группа")
    feed.require(a in feed.BOOKS and b in feed.BOOKS and a != b, "пара")
    dates = {}
    previous = ""
    for g in group:
        feed.require(isinstance(g, feed.Outcome), "строка")
        feed.require(
            type(g.years) is int and g.years == group[0].years and g.years in feed.HORIZONS,
            "срок",
        )
        if g.start is None or g.end is None or g.value is None:
            raise ValueError("UNKNOWN строка")
        try:
            start, end = date.fromisoformat(g.start), date.fromisoformat(g.end)
        except (ValueError, TypeError):
            raise ValueError("STOP дата") from None
        feed.require(previous < g.start and end.year - start.year == g.years, "порядок")
        for d in (start, end):
            feed.require(d.month == 12 and dates.setdefault(d.year, d) == d, "граница")
        previous = g.start
        feed.require(isinstance(g.value, dict), "оценки")
        for name in (a, b):
            value = g.value.get(name)
            if value is None:
                raise ValueError("UNKNOWN оценка")
            feed.require(type(value) is Q and value > 0, "капитал")


def _witness(x, y, k, mean):
    """Полезность min(w, t) и ее строго возрастающий вариант"""
    cap = y[k - 1]
    delta = sum(min(v, cap) - min(w, cap) for v, w in zip(x, y)) / len(x)
    feed.require(delta < 0, "свидетель")
    slope = Q(1, 1 + max(0, (2 * mean) // (-delta)))
    feed.require(delta + slope * mean < 0, "строгая полезность")
    return {
        "cap": feed.ratio(cap),
        "delta": feed.ratio(delta),
        "slope": feed.ratio(slope),
    }


def concave(group, a, b):
    """Сравнение слева направо, gap сохраняет знак до отсечения нулем"""
    _check(group, a, b)
    if not group:
        return {"status": "UNKNOWN", "reason": "нет отрезков"}
    x = sorted(g.value[a] for g in group)
    y = sorted(g.value[b] for g in group)
    total = Q(0)
    k, gap = 1, y[0] - x[0]
    for i, (v, w) in enumerate(zip(x, y), 1):
        total += w - v
        if total > i * gap:
            k, gap = i, total / i
    mean = -total / len(x)
    result = {
        "status": "PASS",
        "holds": gap <= 0,
        "equal": x == y,
        "supplement": feed.ratio(max(0, gap)),
        "k": k,
        "gap": feed.ratio(gap),
        "mean_delta": feed.ratio(mean),
    }
    if gap > 0:
        result["right_utility"] = _witness(x, y, k, mean)
    else:
        result["right_utility"] = None
        result["reason"] = "строгое предпочтение справа невозможно"
    return result


def study():
    cases = {key: concave(group, a, b) for key, group, a, b in feed.cases()}
    summary = {}
    for h in feed.HORIZONS:
        rows = {p: cases[f"{p}/{h}"] for p in feed.DIRECTIONS}
        summary[str(h)] = {
            "dominates": [p for p, v in rows.items() if v["holds"] and not v["equal"]],
            "equal": [p for p in feed.PAIRS if rows[p]["equal"]],
            "incomparable": [
                p for p in feed.PAIRS if not rows[p]["holds"] and not rows[p[::-1]]["holds"]
            ],
        }
    return {"cases": cases, "summary": summary}
