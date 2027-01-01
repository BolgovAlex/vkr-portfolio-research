"""Минимум максимального отставания по двум прогнозам на входах R154"""

from math import fsum, isfinite, log
from pathlib import Path
import sys
import numpy as np
from scipy.optimize import minimize

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r154 import feed as old
from r154.feed import DAYS, DELTA, EPS, LAWS, interval, require

RULES = ("U", "H", "B", "XH", "XB", "C")
PAD = 1e-11
WIDTH = 1e-8
OPTS = {"ftol": 1e-13, "maxiter": 500}


def opportunity(s):
    return (
        s["budget"] > EPS
        and s["total"] - s["budget"] > EPS
        and sum(z > EPS for z in s["caps"]) >= 2
    )


def repair(s, p):
    caps = np.array(s["caps"])
    require(np.isfinite(p).all(), "Покупки")
    y = np.clip(p, 0, caps)
    r = s["budget"] - fsum(y)
    if r:
        for i in np.argsort(-(caps - y if r > 0 else y), kind="stable"):
            y[i] = min(caps[i], max(0.0, y[i] + r))
            r = s["budget"] - fsum(y)
            if abs(r) < 1e-15:
                break
    require(abs(r) < 1e-12, "Баланс")
    return y


def criterion(s, m, p):
    if not s["ready"]:
        return log(s["A"]), np.zeros(0)
    z = s["paths"][m]
    w = s["A"] + z @ (s["hold"] + np.asarray(p))
    require(np.isfinite(w).all() and w.min() > 0, "Сценарий")
    return float(np.mean(np.log(w))), np.mean(z / w[:, None], axis=0)


def gap(s, p, v):
    best = old.allocate(s["caps"], s["budget"], v)
    return max(0.0, float(v @ (np.array(best) - p)))


def ends(s, m):
    def fg(p):
        gain, v = criterion(s, m, p)
        return -100 * gain, -100 * v

    for start in (m, "U"):
        p = np.array(s["p"][start])
        if opportunity(s):
            res = minimize(
                fg,
                p,
                method="SLSQP",
                jac=True,
                bounds=[(0, t) for t in s["caps"]],
                options=OPTS,
                constraints=dict(
                    type="eq",
                    fun=lambda x: x.sum() - s["budget"],
                    jac=lambda x: np.ones_like(x),
                ),
            )
            p = repair(s, res.x)
        level, v = criterion(s, m, p)
        error = gap(s, p, v)
        if error <= WIDTH / 8:
            return p, (level - PAD, level + error + PAD)
    raise ValueError("STOP точность оптимума")


def mixtures(a, b):
    yield 0.0
    yield 1.0
    diff = a - b
    for i in range(len(a)):
        for j in range(i):
            den = diff[i] - diff[j]
            if den:
                t = (b[j] - b[i]) / den
                if 0 < t < 1:
                    yield float(t)


def bounds(s, p, limits):
    f, g = zip(*(criterion(s, m, p) for m in LAWS), strict=True)
    lo, hi = np.asarray(limits).T - np.asarray(f)
    values = (
        (t * lo[0] + (1 - t) * lo[1] - gap(s, p, t * g[0] + (1 - t) * g[1]), t)
        for t in mixtures(*g)
    )
    dual, mix = max(values)
    return max(0.0, dual - PAD), max(0.0, float(max(hi)) + PAD), mix


def compromise(s, h, b, limits):
    target = np.mean(limits, axis=1)

    def evaluate(x):
        f, g = zip(*(criterion(s, m, x[:-1]) for m in LAWS), strict=True)
        return np.asarray(f), np.asarray(g)

    n = len(h)
    eq = np.r_[np.ones(n), 0.0]
    obj = np.r_[np.zeros(n), 1.0]
    constraints = [
        dict(type="eq", fun=lambda x: x[:-1].sum() - s["budget"], jac=lambda x: eq),
        dict(
            type="ineq",
            fun=lambda x: 100 * (evaluate(x)[0] - target) + x[-1],
            jac=lambda x: np.column_stack((100 * evaluate(x)[1], np.ones(2))),
        ),
    ]
    for p in (np.array(s["p"]["U"]), (h + b) * 0.5, h, b):
        if opportunity(s):
            initial = np.r_[
                p, 100 * max(target - [criterion(s, m, p)[0] for m in LAWS])
            ]
            sol = minimize(
                lambda x: (x[-1], obj),
                initial,
                method="SLSQP",
                jac=True,
                bounds=[(0, d) for d in s["caps"]] + [(None, None)],
                constraints=constraints,
                options=OPTS,
            )
            p = repair(s, sol.x[:-1])
        low, high, t = bounds(s, p, limits)
        if 0 <= high - low <= WIDTH:
            return p, (low, high), t
    raise ValueError("STOP точность компромисса")


def classify(bound):
    low, high = bound
    require(0 <= low <= high and isfinite(high), "Границы")
    return "YES" if high <= DELTA else "NO" if low > DELTA else "UNKNOWN"


def decide(s):
    h, lh = ends(s, "H")
    b, lb = ends(s, "B")
    c, br, t = compromise(s, h, b, (lh, lb))
    orders = dict(
        s["p"], XH=tuple(map(float, h)), XB=tuple(map(float, b)), C=tuple(map(float, c))
    )
    x = {
        k: tuple(v + y for v, y in zip(s["hold"], p, strict=True))
        for k, p in orders.items()
    }
    for k, p in orders.items():
        require(
            abs(fsum(p) - s["budget"]) <= EPS
            and all(0 <= v <= d + EPS for v, d in zip(p, s["caps"], strict=True)),
            "Покупки",
        )
        require(
            max(x[k], default=0) <= s["A"] * 0.1 + EPS
            and fsum(x[k]) <= s["A"] * 0.8 + EPS,
            "Лимиты",
        )
    f = {m: {k: criterion(s, m, p)[0] for k, p in orders.items()} for m in LAWS}
    limits = dict(H=lh, B=lb)
    regrets = {
        k: tuple(
            max(0.0, max(limits[m][i] - f[m][k] for m in LAWS) + pad)
            for i, pad in enumerate((-PAD, PAD))
        )
        for k in RULES
    }
    require(br[0] <= min(v[1] for v in regrets.values()), "Нижняя оценка")
    return dict(
        s,
        p=orders,
        x=x,
        f=f,
        limits=limits,
        regrets=regrets,
        choice=opportunity(s),
        bound=br,
        mix=t,
        status=classify(br),
    )


def panel(root, *, rho_pct=0, slip_bp=0, with_close=False):
    require(
        not with_close or (rho_pct, slip_bp) == (0, 0),
        "Исходы только для основной пробы",
    )
    rows = tuple(
        decide(s) for s in old.walk(Path(root), rho_pct=rho_pct, slip_bp=slip_bp)
    )
    require(len(rows) == 270 and sum(r["ready"] for r in rows) == 205, "Охват")
    if not with_close:
        return rows
    result = []
    events = old.previous.events(Path(root), with_close=True, through=DAYS[-2])
    for s in rows:
        kind, src = next(events)
        tag, end = next(events)
        require(
            kind == "signal"
            and tag == "close"
            and src["job"]["day"] == s["day"] == end["day"]
            and end["end"] == s["end"],
            "Календарь",
        )
        actual = tuple(end["actual"])
        require(
            len(actual) == len(s["c"])
            and all(a is not None and isfinite(a) and a >= -1 for a in actual),
            "UNKNOWN исход",
        )
        net = {k: log(s["A"] + old.change(v, actual)) for k, v in s["x"].items()}
        result.append(dict(s, actual=actual, net=net))
    require(next(events, None) is None, "Лишняя дата")
    return tuple(result)
