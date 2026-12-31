"""Поправка Келли при общей корзине и двух размерах позиции"""

from math import fsum, isfinite, log, log1p
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous
from r143.results.sol_1.api import block_indices

DAYS = previous.DAYS[: previous.DAYS.index(previous.STRICT_END) + 1]
LAWS = ("H", "B")
SIZES = ("E", "HALF")
BASKETS = (*SIZES, "H", "B", "M")
FEE_BP = 10
EPS = 1e-10
DELTA = log1p(0.005) / 12


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def loss(y):
    """Разность простого и логарифмического прироста, включая малые изменения"""
    require(isfinite(y) and y > -1, "Изменение портфеля")
    if abs(y) < 1e-4:
        return fsum((-y) ** k / k for k in range(2, 7))
    return y - log1p(y)


def score(v, l):
    require(isfinite(v) and v > 0 and isfinite(l) and l >= 0, "Прогноз и оценка")
    return log(v) + l / v


def interval(values, block=6):
    """Парный интервал по календарю с новым знаменателем в каждом повторе"""
    require(block in (3, 6, 12) and len(values) == len(DAYS) - 1, "Календарь интервала")
    indices = block_indices(len(values), block)
    active = np.array([v is not None for v in values])
    x = np.array([0.0 if v is None else v for v in values], dtype=float)
    n = int(active.sum())
    counts = active[indices].sum(axis=1)
    require(
        n > 0 and counts.min() > 0 and np.isfinite(x).all(), "Нет опоры для интервала"
    )
    means = x[indices].sum(axis=1) / counts
    order = np.argsort(means, kind="stable")
    lo, hi = np.quantile(means, (0.025, 0.975), method="linear")
    support = []
    for p in (0.025, 0.975):
        pos = (len(order) - 1) * p
        i = int(pos)
        members = indices[order[i]]
        if pos > i:
            members = np.union1d(members, indices[order[i + 1]])
        support.append(int(np.count_nonzero(np.abs(x[np.unique(members)]) > EPS)))
    return dict(
        n=n,
        mean=fsum(x) / n,
        low=float(lo),
        high=float(hi),
        support=(int(np.count_nonzero(np.abs(x) > EPS)), *support),
    )


def point(c, e, w, fee_bp=FEE_BP, slip_bp=0):
    """Платежи с одного входящего состава при неблагоприятной цене на обеих сторонах"""
    require(fee_bp in (0, 3, 5, 10, 25, 50) and slip_bp in (0, 1, 10, 100), "Ставка")
    require(
        len(w) == len(c) and min((*c, *w, e)) >= 0 and fsum(c) + e <= 1 + EPS,
        "Исходные доли",
    )
    require(max(w, default=0) <= 0.1 + EPS and fsum(w) <= 0.8 + EPS, "Лимиты")
    f, s = fee_bp / 10000, slip_bp / 10000
    a = 1.0
    for _ in range(16):
        diff = tuple(a * v - x for v, x in zip(w, c, strict=True))
        buys = fsum(max(z, 0.0) for z in diff)
        sales = fsum((e, *(max(-z, 0.0) for z in diff)))
        slippage = s * (buys + sales)
        fee = f * ((1 + s) * buys + (1 - s) * sales)
        remaining = 1 - slippage - fee
        if abs(a - remaining) <= 1e-15 and remaining > 0:
            return dict(
                A=remaining, buys=buys, sales=sales, commission=fee, slippage=slippage
            )
        a = remaining
    raise ValueError("Стоимость перехода")


def change(w, r):
    return fsum(v * x for v, x in zip(w, r, strict=True))


def forecast(w, paths):
    series = tuple(change(w, r) for r in paths)
    require(len(series) > 0, "Нет сценариев")
    return dict(
        mu=fsum(series) / len(series), v=fsum(loss(y) for y in series) / len(series)
    )


def choose(stats, points, law):
    require(law in LAWS, "Источник поправки")

    def value(key):
        return log(points[key]["A"]) + stats[key]["H"]["mu"] - stats[key][law]["v"]

    return "E" if value("E") - value("HALF") > EPS else "HALF"


def action(row, fee_bp=FEE_BP, slip_bp=0):
    points = {
        key: point(row["c"], row["e"], row["w"][key], fee_bp, slip_bp) for key in SIZES
    }
    choice = {
        law: choose(row["stats"], points, law) if row["ready"] else "HALF"
        for law in LAWS
    }
    return points, choice


def signal(src):
    """Сформировать все прогнозы и основной выбор до оценки месяца"""
    job = src["job"]
    books = src["books"]
    m = books["M"]
    c, e = m["c"], m["e"]
    n = len(c)
    ready = job["ready"]
    require(8 <= n <= 16 if ready else n == 0, "Размер корзины")
    w = {
        k: tuple(t / (1 - books[k]["fee"]) for t in books[k]["x"])
        for k in ("H", "B", "M", "E")
    }
    if ready:
        require(all(abs(x - 0.8 / n) <= EPS for x in w["E"]), "Равные веса")
        w["E"] = (0.8 / n,) * n
    w["HALF"] = tuple(x / 2 for x in w["E"])
    require(
        all(
            len(q) == n
            and max(q, default=0) <= 0.1 + EPS
            and min(q, default=0) >= 0
            and fsum(q) <= 0.8 + EPS
            for q in w.values()
        ),
        "Структуры",
    )
    stats = {k: {} for k in BASKETS}
    if ready:
        for law, nodes in (("H", previous.historical(job)), ("B", src["nodes"])):
            paths = previous.scenarios(job, nodes)
            require(paths.shape == (len(job["history"]), n), "Совместные наблюдения")
            for key in BASKETS:
                stats[key][law] = forecast(w[key], paths)
                if key in SIZES:
                    require(
                        stats[key][law]["v"] > 0, "Нулевой прогноз на активной корзине"
                    )
    row = dict(day=job["day"], end=job["end"], ready=ready, w=w, c=c, e=e, stats=stats)
    row["points"], row["choice"] = action(row)
    return row


def walk(root):
    events = previous.events(root, with_close=True, through=DAYS[-2])
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, src = next(events)
        require(
            kind == "signal" and (src["job"]["day"], src["job"]["end"]) == (day, end),
            "Сигнал",
        )
        row = signal(src)
        kind, closed = next(events)
        require(
            kind == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        r = tuple(closed["actual"])
        require(
            len(r) == len(row["c"])
            and all(x is not None and isfinite(x) and x >= -1 for x in r),
            "Исход в окне",
        )
        y = {k: change(row["w"][k], r) for k in BASKETS}
        for key in ("H", "B", "M", "E"):
            g = (1 - src["books"][key]["fee"]) * (1 + y[key])
            require(
                abs(closed["books"][key]["multiplier"] - g) <= EPS,
                "Исход исходного счета",
            )
        yield dict(**row, y=y)
    require(next(events, None) is None, "Выход за границу")
