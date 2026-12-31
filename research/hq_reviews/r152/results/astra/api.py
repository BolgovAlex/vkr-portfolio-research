"""Парный прогноз нелинейной поправки к росту одной корзины"""

from math import fsum, isfinite

from r152 import feed


def _observe(row):
    """Только оценка зафиксированных прогнозов после открытия исхода"""
    if not row["ready"]:
        return None
    stats = row["stats"]
    v = {s: {k: stats[s][k]["v"] for k in ("H", "B")} for s in ("E", "HALF")}
    feed.require(all(isfinite(x) and x > 0 for pair in v.values() for x in pair.values()),
                 "Нет положительного прогноза на активной корзине")
    actual = feed.loss(row["y"]["E"])
    gap = actual - feed.loss(row["y"]["HALF"])
    result = {"observed": actual}
    for model in ("H", "B"):
        level = v["E"][model]
        result[model] = level
        result["level_" + model] = (level - actual) ** 2
        result["gap_" + model] = (level - v["HALF"][model] - gap) ** 2
    result["score"] = feed.score(result["B"], actual) - feed.score(result["H"], actual)
    feed.require(all(isfinite(x) for x in result.values()), "Неконечная ошибка")
    return result


def _primary(observations) -> tuple[dict, dict, tuple]:
    values = tuple(obs["score"] if obs is not None else None for obs in observations)
    interval: dict = feed.interval(values, block=6)
    gap = fsum(obs["gap_B"] - obs["gap_H"] for obs in observations if obs is not None)
    answer = {key: interval[key] for key in ("n", "mean", "low", "high")}
    answer["gap_mse"] = gap / interval["n"]
    return answer, interval, values


def forecast(rows) -> dict:
    """Контраст S и превышение MSE разности поправок в квадрате исходных долей"""
    return _primary(tuple(_observe(row) for row in rows))[0]
