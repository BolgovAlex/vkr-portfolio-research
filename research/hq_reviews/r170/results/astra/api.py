"""Сертификаты допустимости первого платежа R170"""

from typing import Any

from r170 import feed


def _dot(x, y):
    return sum((a * b for a, b in zip(x, y, strict=True)), feed.ZERO)


def _threshold(paths, y, level):
    """Проверка точного ES до комиссии по суммам k наибольших потерь"""
    lo, hi = None, level
    flat = False
    for law in feed.LAWS:
        losses = sorted((-_dot(y, r) for r in paths[law]), reverse=True)
        n = len(losses)
        feed.require(n > 0, "STOP - пустой закон")
        prefix = feed.ZERO
        for k, loss in enumerate(losses, 1):
            prefix += loss
            # (n - 20k)t <= n * level - 20 * prefix
            a = n - 20 * k
            b = n * level - 20 * prefix
            if a > 0:
                hi = min(hi, b / a)
            elif a < 0:
                lo = b / a if lo is None else max(lo, b / a)
            else:
                feed.require(b >= 0, "STOP - хвост выше оценки")
                flat |= b == 0
    feed.require(lo is not None and lo <= hi, "STOP - нет общего порога")
    feed.require(flat or lo == hi, "STOP - оценка завышена для данного пакета")
    return lo, hi


def _linear_minimum(cost, d, u):
    """Цена граничного выпуска и стоимость заполнения ограниченных покупок"""
    feed.require(0 <= u <= sum(d, feed.ZERO), "STOP - объем платежа")
    if not u:
        return feed.ZERO
    capacity = feed.ZERO
    for price, cap in sorted(zip(cost, d, strict=True)):
        capacity += cap
        if capacity >= u:
            discount = sum(
                (limit * max(feed.ZERO, price - a)
                 for a, limit in zip(cost, d, strict=True)), feed.ZERO
            )
            return price * u - discount
    raise ValueError("STOP - недостаточная емкость")


def _dual(book, paths, witness):
    """Проверка одного набора хвостовых масс и нижней границы для всех p"""
    theta, weights = witness["theta"], witness["w"]
    feed.require(
        len(theta) == len(weights) == 2 and min(theta) >= 0
        and sum(theta) == 1 and sum(map(sum, weights)) == 1,
        "STOP - нормировка масс",
    )
    cost = [feed.ZERO] * len(book["h"])
    for law, share, masses in zip(feed.LAWS, theta, weights, strict=True):
        matrix = paths[law]
        n = len(matrix)
        feed.require(n == len(masses) > 0, "STOP - число масс")
        for mass, row in zip(masses, matrix, strict=True):
            feed.require(0 <= mass and n * mass <= 20 * share, "STOP - предел массы")
            if mass:
                cost = [a - mass * r for a, r in zip(cost, row, strict=True)]

    base = _dot(cost, book["h"]) + feed.F * (book["S"] + book["U"])
    bound = base + _linear_minimum(cost, book["d"], book["U"])
    point = base + _dot(cost, witness["p"])
    feed.require(
        bound == witness["lower"] and bound <= point <= witness["upper"],
        "STOP - неверная нижняя граница",
    )
    return bound


def _check(book, paths):
    u, total = book["U"], book["P"]
    feed.require(
        u == min(total, book["C"] / (1 + feed.F)) and total == sum(book["d"]),
        "STOP - доступный объем",
    )
    final: dict[str, Any] = feed.partial(book, book["d"])
    feed.require(
        final["y"] == book["z"] and final["final_cash"] >= 0
        and book["target_risk"] <= feed.BUDGET,
        "STOP - завершение",
    )
    _threshold(paths, final["y"], book["target_risk"] - final["fee"])

    def allowed(p, upper):
        state: dict[str, Any] = feed.partial(book, p)
        feed.require(
            sum(p) == u and state["cash"] >= 0 and state["final_cash"] == final["final_cash"],
            "STOP - платеж до зачисления",
        )
        _threshold(paths, state["y"], upper - state["fee"])
        return upper <= feed.BUDGET

    prop, witness = book["prop"], book["witness"]
    feed.require(
        all(total * v == u * d for v, d in zip(prop, book["d"], strict=True)),
        "STOP - пропорции",
    )
    unique = u == 0 or u == total or sum(d > 0 for d in book["d"]) == 1
    chosen = None
    if allowed(prop, book["prop_risk"]):
        status, chosen = "PROP", prop
        feed.require(witness is None, "STOP - лишнее предложение")
    elif unique:
        feed.require(witness is None and u < total, "STOP - единственный пакет")
        status = "STOP"
    elif witness is None:
        status = "UNKNOWN"
    else:
        feasible = allowed(witness["p"], witness["upper"])
        lower = _dual(book, paths, witness)
        if feasible:
            status, chosen = "ALLOC", witness["p"]
        elif lower > feed.BUDGET:
            status = "STOP"
        else:
            status = "UNKNOWN"

    feed.require(
        status == book["status"] and chosen == book["chosen"],
        "STOP - расхождение решения",
    )
    return status, unique


def certify(rows):
    """Разделяем доказанный отказ, найденный пакет и пробел в доказательстве"""
    result = {
        key: dict(active=0, prop=0, alloc=0, stop=0, unknown=0, staged=0,
                  forced_stop=0, dual_stop=0, witness=0, positive=0)
        for key in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for key, counts in result.items():
            book = row["books"][key]
            status, unique = _check(book, row["paths"])
            counts["active"] += 1
            counts[status.lower()] += 1
            counts["staged"] += int(status in ("PROP", "ALLOC") and 0 < book["U"] < book["P"])
            counts["forced_stop"] += int(status == "STOP" and unique)
            counts["dual_stop"] += int(status == "STOP" and not unique)
            counts["witness"] += int(book["witness"] is not None)
            counts["positive"] += int(status == "ALLOC" and book["U"] > 0)
    return result
