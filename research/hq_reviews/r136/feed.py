"""Сигнал, два конца допустимого отрезка и закрытие разовой пробы"""

import sys
from pathlib import Path
from math import fsum, isfinite, log1p
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as prior

DAYS, STRICT_END = prior.DAYS, prior.STRICT_END
BASE = 0.001
RATES = (0.0, 0.0005, BASE, 0.0025, 0.005)
RULES = ("floor", "half", "full", "history", "robust")
TOL = 1e-10


def turnover(c, e, w):
    return fsum((e, *(abs(a - b) for a, b in zip(w, c, strict=True))))


def ends(c, e, x, t):
    """Фиксировать стоимость акций после соразмерного уменьшения цели"""
    if (
        len(c) != len(x)
        or t not in RATES
        or not all(isfinite(a) and a >= 0 for a in (*c, *x, e))
        or fsum((*c, e)) > 1 + TOL
    ):
        raise ValueError("Исходные доли или тариф")
    scale = max(fsum(x) / 0.8, max(x, default=0.0) / 0.1)

    def fits(a):
        return a * scale + t * turnover(c, e, [a * v for v in x]) <= 1

    a = 1.0
    if not fits(a):
        lo, hi = 0.0, 1.0
        for _ in range(64):
            mid = (lo + hi) / 2
            if fits(mid):
                lo = mid
            else:
                hi = mid
        a = lo
    z = tuple(a * v for v in x)
    u = 0.1 * (1 - t * turnover(c, e, z))
    b = tuple(min(v, u) for v in c)
    pos = tuple(max(v - h, 0.0) for v, h in zip(z, b, strict=True))
    neg = tuple(max(h - v, 0.0) for v, h in zip(z, b, strict=True))
    p, n = fsum(pos), fsum(neg)
    if min(p, n) == 0:
        y = z
    elif p >= n:
        y = tuple(h + (p - n) / p * v for h, v in zip(b, pos, strict=True))
    else:
        y = tuple(h - (n - p) / n * v for h, v in zip(b, neg, strict=True))
    if (
        abs(fsum(y) - fsum(z)) > TOL
        or abs(turnover(c, e, z) - turnover(c, e, y) - 2 * min(p, n)) > TOL
    ):
        raise ValueError("Оборот на концах")
    return dict(y=y, z=z, u=u, a=a, P=p, N=n)


def blend(y, z, l):
    if not isfinite(l) or not 0 <= l <= 1:
        raise ValueError("Доля перехода")
    if l == 0 or y == z:
        return y
    if l == 1:
        return z
    return tuple((1 - l) * i + l * j for i, j in zip(y, z, strict=True))


def gap(s, scenarios):
    y, z = s["y"], s["z"]
    if not len(scenarios) or not np.isfinite(scenarios).all() or np.min(scenarios) < -1:
        raise ValueError("Сценарии")
    ty, tz = (turnover(s["c"], s["e"], w) for w in (y, z))

    def one(r):
        baseline = fsum(
            (1.0, -s["t"] * ty, *(v * a for v, a in zip(y, r, strict=True)))
        )
        diff = fsum(
            (
                -s["t"] * (tz - ty),
                *((v - u) * a for u, v, a in zip(y, z, r, strict=True)),
            )
        )
        return log1p(diff / baseline)

    return float(fsum(map(one, scenarios)) / len(scenarios))


def choose(h, b):
    if not all(map(isfinite, (h, b))):
        raise ValueError("Ожидаемый выигрыш")
    p = max(0.0, h, b)
    n = max(0.0, -h, -b)
    return dict(
        floor=0.0,
        half=0.5,
        full=1.0,
        history=float(h > 0),
        robust=p / (p + n) if p + n else 0.0,
    )


def make(base, t):
    c, e, x = base["c"], base["e"], base["x"]
    s = dict(base, t=t, **ends(c, e, x, t))
    h, b = (gap(s, s[k]) if s["ready"] else 0.0 for k in ("H", "B"))
    fractions = choose(h, b)
    weights = {k: blend(s["y"], s["z"], l) for k, l in fractions.items()}
    for w in weights.values():
        wealth = 1 - t * turnover(c, e, w)
        if (
            min(w, default=0) < 0
            or fsum(w) > 0.8 * wealth + TOL
            or max(w, default=0) > 0.1 * wealth + TOL
        ):
            raise ValueError("Лимиты после комиссии")
    return dict(s, dh=h, db=b, lambdas=fractions, weights=weights)


def signal(row):
    j = row["job"]
    book = row["books"]["H"]
    h = b = None
    if j["ready"]:
        h = prior.scenarios(j, prior.historical(j))
        b = prior.scenarios(j, row["nodes"])
    return dict(
        day=j["day"],
        end=j["end"],
        ready=j["ready"],
        x=tuple(book["x"]),
        c=tuple(book["c"]),
        e=book["e"],
        H=h,
        B=b,
    )


def walk(root, on_signal, *, rates=(BASE,), through=DAYS[-1]):
    """Сначала принять все решения текущего месяца, затем выдать их с исходом"""
    if not rates or len(set(rates)) != len(rates) or any(t not in RATES for t in rates):
        raise ValueError("Список тарифов")
    flow = prior.events(root, with_close=True, through=through)
    for event, row in flow:
        if event != "signal":
            raise ValueError("Сигнал")
        base = signal(row)
        pending = []
        for t in rates:
            s = make(base, t)
            pending.append((s, on_signal(s)))
        event, close = next(flow)
        if (
            event != "close"
            or close["day"] != base["day"]
            or close["end"] != base["end"]
        ):
            raise ValueError("Дата закрытия")
        for s, plan in pending:
            yield s, plan, tuple(close["actual"])
