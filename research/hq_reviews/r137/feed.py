"""Допустимое уменьшение готовых целей при платной сделке и задержке расчетов"""

from math import fsum, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r136 import feed as previous

DAYS, STRICT_END = previous.DAYS, previous.STRICT_END
RULES = previous.RULES
MODES = ("delayed", "available")
METHODS = ("radial", "retain", "matched")
FEE, SHIFT, TOL = 0.001, 0.001, 1e-10
BUY = (1 + FEE) * (1 + SHIFT) - 1
SELL = 1 - (1 - FEE) * (1 - SHIFT)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def package(c, e, v):
    delta = [a - b for a, b in zip(v, c, strict=True)]
    buys = fsum(max(d, 0.0) for d in delta)
    sales = fsum((e, *(max(-d, 0.0) for d in delta)))
    stock = fsum(v)
    capital = 1 - BUY * buys - SELL * sales
    return dict(
        v=v,
        B=buys,
        S=sales,
        A=capital,
        F=stock,
        turn=buys + sales,
        cash=capital - stock,
    )


def radial(c, e, w, delayed, cash):
    total, maxw = fsum(w), max(w, default=0.0)

    def ok(k):
        buys = sales = 0.0
        for a, b in zip(w, c, strict=True):
            diff = k * a - b
            if diff > 0:
                buys += diff
            else:
                sales -= diff
        A = 1 - BUY * buys - SELL * (e + sales)
        return (
            k * maxw <= 0.1 * A
            and k * total <= 0.8 * A
            and (not delayed or (1 + BUY) * buys <= cash)
        )

    if ok(1.0):
        return w
    lo, hi = 0.0, 1.0
    for _ in range(56):
        mid = (lo + hi) / 2
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return tuple(lo * i for i in w)


def retain(c, w, delayed, cash, Q, fixed=None):
    A = 1.0
    for _ in range(24):
        L = tuple(min(i, 0.1 * A) for i in w)
        h = tuple(min(i, j) for i, j in zip(c, L, strict=True))
        H = fsum(h)
        cap = min(fsum(L), 0.8 * A)
        if delayed:
            cap = min(cap, H + cash / (1 + BUY))
        F = cap if fixed is None else fixed
        retained = min(F, H)
        new = 1 - BUY * (F - retained) - SELL * (Q - retained)
        if abs(new - A) <= 1e-15:
            check(F <= cap + TOL, "Недоступный объем при одинаковой экспозиции")
            if F <= H:
                return tuple(i * (F / H if H else 0.0) for i in h)
            room = fsum(j - i for i, j in zip(h, L, strict=True))
            check(F - H <= room + TOL, "Нет места для покупки")
            part = min(1.0, (F - H) / room) if room else 0.0
            return tuple(i + part * (j - i) for i, j in zip(h, L, strict=True))
        A = new
    raise ValueError("Нет сходимости")


def construct(c, e, w, mode):
    Q = fsum((*c, e))
    check(
        mode in MODES
        and len(c) == len(w) <= 16
        and 0 <= Q <= 1 + TOL
        and all(isfinite(x) and x >= 0 for x in (*w, *c, e)),
        "Входные доли",
    )
    delayed = mode == "delayed"
    C = max(0.0, 1 - Q)
    ray = radial(c, e, w, delayed, C)
    v = dict(
        radial=ray,
        retain=retain(c, w, delayed, C, Q),
        matched=retain(c, w, delayed, C, Q, fsum(ray)),
    )
    plans = {k: package(c, e, vec) for k, vec in v.items()}
    for p in plans.values():
        check(
            p["A"] > 0
            and p["F"] <= 0.8 * p["A"] + TOL
            and all(
                0 <= a <= min(b, 0.1 * p["A"]) + TOL
                for a, b in zip(p["v"], w, strict=True)
            ),
            "Границы позиций",
        )
        check(not delayed or (1 + BUY) * p["B"] <= C + TOL, "Недоступная выручка")
        check(
            abs(C + (1 - SELL) * p["S"] - (1 + BUY) * p["B"] - p["cash"]) <= TOL,
            "Денежный баланс",
        )
    check(abs(plans["radial"]["F"] - plans["matched"]["F"]) <= TOL, "Разное вложение")
    check(
        plans["retain"]["F"] + TOL >= plans["radial"]["F"]
        and plans["matched"]["turn"] <= plans["radial"]["turn"] + TOL,
        "Не выполнена граница",
    )
    return plans


def walk(root, on_signal, *, through=DAYS[-1]):
    """Один сигнал исходного H, пять заявленных векторов, два режима выручки"""

    def prepare(s):
        data = dict(
            day=s["day"],
            end=s["end"],
            ready=s["ready"],
            c=s["c"],
            e=s["e"],
            targets=s["weights"],
        )
        data["plans"] = {
            (name, mode): construct(s["c"], s["e"], s["weights"][name], mode)
            for name in RULES
            for mode in MODES
        }
        return data, on_signal(data)

    for _, (data, answer), actual in previous.walk(root, prepare, through=through):
        yield data, answer, actual
