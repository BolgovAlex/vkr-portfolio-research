"""Парные прогнозы на заданных структурах. Поиск весов отсутствует"""

from math import fsum, isclose

from r153 import feed


def _moments(y):
    n = len(y)
    feed.require(n > 0, "Нет сценариев")
    mu = fsum(y) / n
    var = fsum((x - mu) ** 2 for x in y) / n
    loss = fsum(feed.loss(x) for x in y) / n
    level = feed.loss(mu)
    # Относительное отклонение множителя от его среднего дает устойчивую форму остатка
    jensen = fsum(feed.loss((x - mu) / (1 + mu)) for x in y) / n
    feed.require(jensen >= 0 and isclose(loss, level + jensen, rel_tol=1e-11, abs_tol=1e-14),
                 "Разложение потери")
    return dict(var=var, loss=loss, level=level, jensen=jensen)


def _predict(weights, paths):
    result = {}
    for law in feed.LAWS:
        v, e = (_moments(tuple(feed.change(weights[k], scenario) for scenario in paths[law]))
                for k in ("V", "E"))
        for key in v:
            result[key + "_" + law] = v[key] - e[key]
    return result


def _observe(row):
    if not row["ready"]:
        return None
    record = _predict(row["w"], row["paths"])
    actual = feed.loss(row["y"]["V"]) - feed.loss(row["y"]["E"])
    for law in feed.LAWS:
        record["sq_" + law] = (record["loss_" + law] - actual) ** 2
    record["mse"] = record["sq_B"] - record["sq_H"]
    record["actual"] = actual
    return record


def _primary(observations) -> tuple[dict, dict, tuple]:
    values = tuple(obs["mse"] if obs is not None else None for obs in observations)
    interval: dict = feed.interval(values, block=6)
    result = {key: fsum(obs[key] for obs in observations if obs is not None) / interval["n"]
              for key in ("var_H", "var_B", "loss_H", "loss_B")}
    result.update(mse=interval["mean"], low=interval["low"], high=interval["high"])
    return result, interval, values


def forecast(rows) -> dict:
    """V минус E для прогнозов и B минус H для ошибок, без смены единиц"""
    return _primary(tuple(_observe(row) for row in rows))[0]
