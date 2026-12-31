"""Оценка готовых распределений без чтения исходов"""

from math import fsum, isfinite, log, log1p

from r154 import feed


def _capital(value):
    feed.require(isfinite(value) and value > 0, "Недопустимый сценарный капитал")
    return value


def _evaluate(row, law):
    """Средние по сценариям одного источника на одном сигнале"""
    a = _capital(row["A"])
    if not row["ready"]:
        return {k: dict(level=log(a), linear=0., penalty=0., exact=0.) for k in feed.RULES}

    paths, x, p = row["paths"][law], row["x"], row["p"]
    m = len(paths)
    feed.require(m > 0, "Нет сценариев")
    base = tuple(_capital(a + feed.change(x["U"], r)) for r in paths)
    level = fsum(map(log, base)) / m
    result = {"U": dict(level=level, linear=0., penalty=0., exact=0.)}
    for action in feed.LAWS:
        step = tuple(i - j for i, j in zip(p[action], p["U"], strict=True))
        z = tuple(feed.change(step, r) / v for r, v in zip(paths, base, strict=True))
        linear = feed.change(step, row["scores"][law])
        penalty = fsum(feed.loss(t) for t in z) / m
        exact = fsum(log1p(t) for t in z) / m
        direct = fsum(log(_capital(a + feed.change(x[action], r))) for r in paths) / m
        feed.require(penalty >= 0 and abs(linear - fsum(z) / m) <= 1e-13
                     and abs(exact - (linear - penalty)) <= 1e-13
                     and abs(direct - level - exact) <= 1e-13, "Разложение шага")
        result[action] = dict(level=direct, linear=linear, penalty=penalty, exact=exact)
    return result


def _summarize(panel):
    n = len(panel)
    feed.require(n > 0, "Пустой календарь")
    result = {}
    for law in feed.LAWS:
        own = [entry[law][law] for entry in panel]
        values = {key: fsum(r[key] for r in own) / n for key in ("linear", "penalty", "exact")}
        result[law] = dict(**values, negative=sum(r["exact"] < -feed.EPS for r in own))
    return result


def _panel(rows):
    return tuple({law: _evaluate(row, law) for law in feed.LAWS} for row in rows)


def forecast(rows) -> dict:
    """Собственные шаги H и B относительно U в исходных единицах по всему календарю"""
    return _summarize(_panel(rows))
