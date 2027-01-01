"""Минимальный оборот при двух ограничениях на потерю прогнозного лог-роста"""

from math import fsum, isfinite, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r136 import feed as line
from r136.results.sol_2.api import package, mark
from r136.results.sol_3.api import funding
from r136.results.sol_4.api import package as execution
from r152.feed import DELTA, DAYS, EPS, interval, require

MODELS = ("H", "B")
CONTROLS = ("robust", "half", "full", "hist")
RULES = ("joint", *CONTROLS)
RATE = line.BASE
STEPS = 44


def relative(y, z, ty, tz, scenarios):
    """Относительное изменение капитала в сценарии при переходе от полного к экономному пакету"""
    answer = []
    for r in scenarios:
        base = fsum((1.0, -RATE * tz, *(w * a for w, a in zip(z, r, strict=True))))
        diff = fsum(
            (RATE * (tz - ty), *((v - w) * a for v, w, a in zip(y, z, r, strict=True)))
        )
        require(
            base > 0 and isfinite(base) and isfinite(diff) and diff > -base,
            "Капитал сценария",
        )
        answer.append(diff / base)
    require(len(answer) > 0, "Нет сценариев")
    return tuple(answer)


def gain(ratios, lam):
    """Ожидаемый лог-рост минус полный переход"""
    require(0 <= lam <= 1 and len(ratios) > 0, "Доля")
    return fsum(log1p((1 - lam) * r) for r in ratios) / len(ratios)


def bracket(ratios):
    if gain(ratios, 0) >= -DELTA:
        return 0.0, 0.0
    lo, hi = 0.0, 1.0
    for _ in range(STEPS):
        mid = (lo + hi) / 2
        if gain(ratios, mid) >= -DELTA:
            hi = mid
        else:
            lo = mid
    require(
        hi - lo <= 2.0 ** (-STEPS) and gain(ratios, lo) < -DELTA <= gain(ratios, hi),
        "Скобка",
    )
    return lo, hi


def decide(s):
    require(s["t"] == RATE, "Ставка")
    y, z = s["y"], s["z"]
    ty, tz = (line.turnover(s["c"], s["e"], w) for w in (y, z))
    require(ty <= tz + EPS and abs(fsum(y) - fsum(z)) <= EPS, "Отрезок")
    ratios = {}
    spans = {}
    for m in MODELS:
        ratios[m] = relative(y, z, ty, tz, s[m]) if s["ready"] else (0.0,)
        require(abs(gain(ratios[m], 0) + s["d" + m.lower()]) <= EPS, "Связь с R136")
        spans[m] = bracket(ratios[m])
    hist = spans["H"][1]
    joint = max(hist, spans["B"][1])
    require(
        all(gain(ratios[m], joint) >= -DELTA - 1e-14 for m in MODELS), "Предел прогноза"
    )
    lambdas = dict(s["lambdas"], hist=hist, joint=joint)
    weights = dict(
        s["weights"], hist=line.blend(y, z, hist), joint=line.blend(y, z, joint)
    )
    row = dict(s, lambdas=lambdas, weights=weights, ratios=ratios, spans=spans)
    turn = {}
    for name in RULES:
        w, t, _ = package(row, name)
        expected = ty + (tz - ty) * lambdas[name]
        require(
            abs(t - expected) <= EPS and abs(fsum(w) - fsum(z)) <= EPS,
            "Оборот и доля акций",
        )
        turn[name] = t
    require(turn["hist"] - EPS <= turn["joint"] <= turn["full"] + EPS, "Вложение")
    return dict(row, turn=turn)


def walk(root, *, with_close=False):
    events = line.prior.events(Path(root), with_close=with_close, through=DAYS[-2])
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, src = next(events)
        require(
            kind == "signal" and (src["job"]["day"], src["job"]["end"]) == (day, end),
            "Сигнал",
        )
        row = decide(line.make(line.signal(src), RATE))
        if with_close:
            kind, closed = next(events)
            require(
                kind == "close" and (closed["day"], closed["end"]) == (day, end),
                "Закрытие",
            )
            actual = tuple(closed["actual"])
            net = {name: mark(package(row, name), actual)["growth"] for name in RULES}
            require(
                all(g is not None and isfinite(g) for g in net.values()),
                "UNKNOWN исход",
            )
            row.update(net=net, actual=actual)
        yield row
    require(next(events, None) is None, "Конец календаря")


def panel(root, *, with_close=False):
    rows = tuple(walk(root, with_close=with_close))
    require(len(rows) == 270 and sum(r["ready"] for r in rows) == 205, "Охват")
    return rows
