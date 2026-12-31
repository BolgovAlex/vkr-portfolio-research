"""Одно закрытие, только показатели для агрегирования"""

from math import ceil, fsum, log1p, sqrt

import numpy as np
from scipy.stats import rankdata

from r135 import feed

MODELS = ("stumps", "trees")
CONTROLS = ("reversal", "historical", "boost")
PAIRS = (("trees", "stumps"),) + tuple((m, b) for m in MODELS for b in CONTROLS)
TRIALS = PAIRS + tuple((name, "keep") for name in MODELS + CONTROLS)
BP = 10000


def quarter(prediction):
    """Число мест по выпуску и факт деления группы на границе"""
    score = np.asarray(prediction)
    slots = ceil(len(score) / 4)
    boundary = np.sort(score)[-slots]
    tied = score == boundary
    above = score > boundary
    left = slots - int(above.sum())
    size = int(tied.sum())
    return above.astype(float) + tied * (left / size), left < size


def center(values):
    return 2 * rankdata(values, method="average") - len(values) - 1


def quality(prediction, actual) -> dict:
    score = np.asarray(prediction)
    slots, cut = quarter(score)
    constant = bool(np.ptp(score) == 0)
    rho = edge = None
    if None not in actual:
        x, y = center(score), center(actual)
        squared = float(x @ x) * float(y @ y)
        if squared:
            rho = float(x @ y) / sqrt(squared)
        # У константы четверть совпадает с полной средней
        k = ceil(len(actual) / 4)
        edge = BP * fsum((float(q) / k - 1 / len(actual)) * v
                         for q, v in zip(slots, actual, strict=True))
        if constant or not (y @ y):
            edge = 0.
    return dict(rho=rho, edge=edge, cut=cut, constant=constant)


def known_sum(weights, actual, offset=0.):
    if any(w != 0 and v is None for w, v in zip(weights, actual, strict=True)):
        return None
    return fsum(w * (v + offset) for w, v in zip(weights, actual, strict=True) if w != 0)


def effect(row, left, right) -> dict:
    """Разность действий из одного состояния H, без следующей ребалансировки"""
    a, b = (row["weights"][name] for name in (left, right))
    actual, lost = row["actual"], row["lost"]
    delta = [v - z for v, z in zip(a, b, strict=True)]
    simple = known_sum(delta, actual)
    growth = None
    ra, rb = known_sum(a, actual), known_sum(b, actual)
    if ra is not None and rb is not None:
        base = 1 - row["order"]["fee"]
        if min(base + ra, base + rb) <= 0 or simple is None:
            raise ValueError("GROWTH")
        growth = BP * log1p(simple / (base + rb))

    lost_mass = lost_value = None
    if lost is not None:
        coeff = [v * d for v, d in zip(delta, lost, strict=True)]
        lost_mass = BP * fsum(coeff)
        cash = known_sum(coeff, actual, offset=1.)
        if cash is not None:
            lost_value = BP * cash
    return dict(distance=BP * fsum(map(abs, delta))/2, growth=growth,
                simple=BP * simple if simple is not None else None,
                lost_mass=lost_mass, lost_value=lost_value)


def observe(row, history):
    record = {k: row[k] for k in ("day", "end", "ready", "rank_ok", "link_ok", "next_ready")}
    if not row["rank_ok"]:
        return record
    if not history or not row["ready"]:
        raise ValueError("HISTORY")
    q, moves = {}, {}
    for key in MODELS + CONTROLS:
        q[key] = quality(row["scores"][key], row["actual"])
        m = row["moves"][key]
        if q[key]["constant"] and m is not None:
            raise ValueError("CONSTANT_MOVE")
        moves[key] = m[2] if m is not None else 0.
    effects = {pair: effect(row, *pair) for pair in TRIALS}
    full = None not in row["actual"]
    record.update(history=history, metrics=q, moves=moves, effects=effects,
                  complete=full, actual_constant=full and len(set(row["actual"])) == 1)
    return record


def scopes(rows):
    strict = [r for r in rows if r["end"] <= feed.STRICT_END]
    return dict(signals=len(rows), ready=sum(int(r["ready"]) for r in rows),
                strict_signals=len(strict), strict_ready=sum(int(r["ready"]) for r in strict),
                strict_rank_ok=sum(int(r["rank_ok"]) for r in strict),
                strict_link_ok=sum(int(r["link_ok"]) for r in strict))
