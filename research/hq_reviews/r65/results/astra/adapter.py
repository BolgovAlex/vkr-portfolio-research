"""Вход для сборки и аналитически заданные точные свидетельства"""

from fractions import Fraction as Q
import importlib.util
from pathlib import Path


def load_geometry():
    spec = importlib.util.spec_from_file_location("astra65_geometry", Path(__file__).with_name("geometry.py"))
    if spec is None or spec.loader is None:
        raise ImportError("geometry.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


geo = load_geometry()


def padded(values):
    return tuple(Q(v, 100) for v in values + [0]*(16 - len(values)))


def scenarios(a, x, r, flat=False):
    """Пары противоположных возмущений и центральные строки, всего 60"""
    deviations = []
    for i in range(16):
        for s in (-1, 1):
            t = [Q(0)]*16
            t[i] = Q(s, 200)
            if flat:
                t[1] = t[0]
            deviations.append(t)
    rows = []
    for t in deviations:
        d = 1 - geo.dot(t, x)
        rows.append(tuple((v + a*b)/d for v, b in zip(r, t)))
    return tuple(rows + [tuple(r)]*(60 - len(rows)))


def fixture(old, target, exit_pct=0, variant="") -> dict:
    """Конструируем свидетельство в обратную сторону, без подбора грани"""
    before, after = padded(old), padded(target)
    turnover = Q(exit_pct, 100) + sum(abs(v-u) for u, v in zip(before, after))
    a = 1 / (1 + geo.F*turnover)
    x = tuple(a*t for t in after)
    c = tuple(a*t for t in before)
    e = a*Q(exit_pct, 100)
    side = tuple((v > u) - (v < u) for u, v in zip(c, x))
    low = tuple(v == 0 for v in x)
    cap = tuple(v == geo.U*a for v in x)
    face = geo.Face(side, low, cap, sum(x) == geo.V*a)
    # Нормированные множители задают ровно требуемый средний наклон
    mu = Q(1, 100) if face.total else Q(0)
    upper = [Q(int(t), 250) for t in cap]
    if variant == "hinge":
        upper[1:3] = [Q(1, 10000), Q(0)]
    lower = [Q(int(t), 500) for t in low]
    tau = geo.F*(1 + geo.V*mu + geo.U*sum(upper))
    r = [mu + b - l + tau*s for b, l, s in zip(upper, lower, side)]
    if variant == "escape":
        r[0] = Q(1, 100)
    if variant == "weak":
        r[0] = tau
    if variant == "wrong_multiplier":
        r[0] -= Q(1, 50)
    returns = scenarios(a, x, r, variant == "flat")
    return dict(c=c, e=e, face=face, returns=returns, point=(a, *x))


def cases():
    yield "mixed_active", fixture([9]*7 + [2, 8], [10]*7 + [5, 5], 2)
    yield "sell_only", fixture([9]*10, [8]*10, 1)
    yield "buy_only", fixture([], [8]*10)
    yield "no_interior", fixture([5, 11, 0, 4], [10, 10, 0, 0], 2)
    yield "inactive_total", fixture([1, 9], [6, 7])
    yield "hold_at_cap", fixture([10, 5, 11, 8, 8, 8, 8, 6, 8], [10]*7 + [6, 4])
    yield "multiple_held_caps", fixture([10, 10, 10, 4], [10, 10, 10, 5], variant="hinge")
    yield "eight_caps", fixture([12, 4], [10]*8)
    yield "all_hold", fixture([5]*16, [5]*16)
    yield "weak_hold", fixture([5], [5], variant="weak")
    yield "flat_direction", fixture([], [8]*10, variant="flat")
    yield "profitable_escape", fixture([], [], variant="escape")
    yield "negative_cap_dual", fixture([], [10], variant="wrong_multiplier")
    item = fixture([10], [10])
    item["e"] = Q(1, 100)
    yield "incompatible", item


def evaluate():
    for name, item in cases():
        yield name, item, geo.certify(**item)


def examples():
    return [dict(case=name, status=r["status"], rank=r["rank"], dimension=r["dimension"])
            for name, _, r in evaluate()]
