"""Выбор очередности покупок при заданных продажах и общей сумме покупки"""

from itertools import groupby
from math import fsum, isfinite, log, log1p
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous
from r152.feed import (
    DAYS,
    DELTA,
    EPS,
    FEE_BP,
    LAWS,
    block_indices,
    change,
    interval,
    loss,
    point,
    require,
)

RULES = ("U", "H", "B")
CASH = (0, 25, 50, 75, 100)
SLIPS = (0, 1, 10, 100)


def allocate(caps, budget, scores=None):
    """Распределение суммы в пределах каждой покупки, равные оценки дают один уровень"""
    total = fsum(caps)
    require(
        all(isfinite(t) and t >= 0 for t in caps) and 0 <= budget <= total,
        "Границы покупок",
    )
    if scores is not None:
        require(len(scores) == len(caps) and all(isfinite(x) for x in scores), "Оценки")
    if budget == total:
        return tuple(caps)
    if not budget:
        return (0.0,) * len(caps)
    if scores is None:
        return tuple(t * (budget / total) for t in caps)
    indexes = sorted((i for i, v in enumerate(caps) if v > 0), key=lambda i: -scores[i])
    result = [0.0] * len(caps)
    for _, group in groupby(indexes, key=scores.__getitem__):
        ids = tuple(group)
        volume = fsum(caps[i] for i in ids)
        remaining = max(0.0, budget - fsum(result))
        part = min(1.0, remaining / volume)
        for i in ids:
            result[i] = caps[i] * part
        if part < 1:
            break
    require(abs(fsum(result) - budget) <= 1e-12, "Баланс распределения")
    return tuple(result)


def envelope(c, e, rho_pct=0, slip_bp=0):
    """Ограничения до чтения прогнозов и результата месяца"""
    require(
        rho_pct in CASH and slip_bp in SLIPS and (not rho_pct or not slip_bp), "Вариант"
    )
    n = len(c)
    require(n == 0 or 8 <= n <= 16, "Список")
    f = FEE_BP / 10000
    s = slip_bp / 10000
    a, b = s + f * (1 + s), s + f * (1 - s)
    weights = (0.8 / n,) * n if n else ()
    full = point(c, e, weights, FEE_BP, slip_bp)
    target = tuple(full["A"] * w for w in weights)
    hold = tuple(min(t, k) for t, k in zip(target, c, strict=True))
    caps = tuple(t - h for t, h in zip(target, hold, strict=True))
    cash = 1 - fsum((*c, e))
    require(cash >= -1e-12, "Свободные деньги")
    cash = max(0.0, cash)
    sales = full["sales"]
    total = fsum(caps)
    spending = cash + rho_pct / 100 * (1 - b) * sales
    budget = min(total, spending / (1 + a))
    remaining = 1 - a * budget - b * sales
    require(
        remaining >= full["A"] - EPS and (1 + a) * budget <= spending + EPS, "Оплата"
    )
    require(rho_pct < 100 or abs(total - budget) <= EPS, "Полный расчет")
    return dict(
        c=c,
        e=e,
        cash=cash,
        sales=sales,
        hold=hold,
        caps=caps,
        total=total,
        budget=budget,
        A=remaining,
        a=a,
        b=b,
        rho_pct=rho_pct,
        slip_bp=slip_bp,
    )


def gradient(A, x, paths):
    """Производная среднего логарифма по номиналам при фиксированных расходах"""
    require(len(paths) > 0 and paths.shape[1] == len(x), "Сценарии")
    final = tuple(A + change(x, r) for r in paths)
    require(all(isfinite(t) and t > 0 for t in final), "Сценарный капитал")
    return tuple(
        fsum(r[i] / g for r, g in zip(paths, final, strict=True)) / len(paths)
        for i in range(len(x))
    )


def decide(env, paths):
    A = env["A"]
    caps = env["caps"]
    hold = env["hold"]
    budget = env["budget"]
    p = {}
    x = {}
    scores = {}
    for k in RULES:
        if k != "U":
            scores[k] = gradient(A, x["U"], paths[k]) if caps else ()
        p[k] = allocate(caps, budget, scores.get(k))
        x[k] = tuple(h + v for h, v in zip(hold, p[k], strict=True))
        require(
            abs(fsum(p[k]) - budget) <= 1e-12
            and fsum(x[k]) <= 0.8 * A + EPS
            and max(x[k], default=0) <= 0.1 * A + EPS
            and all(0 <= v <= t for v, t in zip(p[k], caps, strict=True)),
            "Лимиты",
        )
    return dict(**env, p=p, x=x, paths=paths, scores=scores)


def signal(src, rho_pct=0, slip_bp=0):
    job = src["job"]
    m = src["books"]["M"]
    env = envelope(m["c"], m["e"], rho_pct, slip_bp)
    n = len(m["c"])
    require(n == len(job["keys"]) and bool(n) == bool(job["ready"]), "Состояние")
    paths = {}
    if job["ready"]:
        for k, nodes in (("H", previous.historical(job)), ("B", src["nodes"])):
            paths[k] = previous.scenarios(job, nodes)
            require(
                paths[k].shape == (len(job["history"]), n)
                and np.isfinite(paths[k]).all(),
                "Матрица",
            )
    return dict(
        day=job["day"], end=job["end"], ready=job["ready"], **decide(env, paths)
    )


def walk(root, *, with_close=False, rho_pct=0, slip_bp=0):
    events = previous.events(Path(root), with_close=with_close, through=DAYS[-2])
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, src = next(events)
        require(
            kind == "signal" and (src["job"]["day"], src["job"]["end"]) == (day, end),
            "Сигнал",
        )
        row = signal(src, rho_pct, slip_bp)
        if with_close:
            kind, closed = next(events)
            require(
                kind == "close" and (closed["day"], closed["end"]) == (day, end),
                "Закрытие",
            )
            actual = tuple(closed["actual"])
            require(
                len(actual) == len(row["c"])
                and all(t is not None and isfinite(t) and t >= -1 for t in actual),
                "Исход",
            )
            y = {k: change(row["x"][k], actual) / row["A"] for k in RULES}
            require(all(isfinite(t) and t > -1 for t in y.values()), "Прирост")
            row.update(
                actual=actual, y=y, net={k: log(row["A"]) + log1p(y[k]) for k in RULES}
            )
        yield row
    require(next(events, None) is None, "Календарь")
