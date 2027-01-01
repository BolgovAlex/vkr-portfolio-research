"""Точный ориентир Марковица на вымышленных целых портфелях R160"""

from dataclasses import dataclass, replace
from itertools import product
from math import log1p, prod
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r160 import feed


@dataclass(frozen=True)
class _Candidate:
    order: feed.Order
    total: int
    dispersion: int
    score: int
    h_product: int
    b_product: int


def _best(s, orders):
    """Найти M, H и B на одном конечном множестве"""
    n = len(s.H)
    nav = s.nav
    ranked = {}
    count = 0
    for p in orders:
        h = feed.wealth(s, p, "H")
        changes = tuple(w - nav for w in h)
        total = sum(changes)
        dispersion = n * sum(x * x for x in changes) - total * total
        score = 2 * n * nav * total - 3 * dispersion
        candidate = _Candidate(p, total, dispersion, score, prod(h), prod(feed.wealth(s, p, "B")))
        objectives = (("M", score), ("H", candidate.h_product), ("B", candidate.b_product))
        for name, value in objectives:
            key = (-value, p.turn, p.q)
            if name not in ranked or key < ranked[name][0]:
                ranked[name] = (key, candidate)
        count += 1
    return count, {name: candidate for name, (_, candidate) in ranked.items()}


def _within(best, actual):
    return 200 * best <= 201 * actual


def _metrics(s, candidate, leaders):
    n = len(s.H)
    scale = n * s.nav
    best_h = leaders["H"].h_product
    best_b = leaders["B"].b_product
    h, b = candidate.h_product, candidate.b_product
    return {
        "q": candidate.order.q,
        "turn": candidate.order.turn,
        "mean_bp": 10_000 * candidate.total / scale,
        "variance": candidate.dispersion / (scale * scale),
        "score_bp": 10_000 * candidate.score / (2 * scale * scale),
        "loss_h_bp": 10_000 * log1p((best_h - h) / h) / n,
        "loss_b_bp": 10_000 * log1p((best_b - b) / b) / n,
        "within": _within(best_h, h) and _within(best_b, b),
    }


def _result(s, count, leaders):
    if not count:
        return dict(status="EMPTY", feasible=0, q=None, turn=None, mean_bp=None,
                    variance=None, score_bp=None, loss_h_bp=None, loss_b_bp=None, within=False)
    return dict(status="PLAN", feasible=count, **_metrics(s, leaders["M"], leaders))


def _baseline(s):
    feed.validate(s)
    return _best(s, feed.feasible(s))


def markowitz(s):
    """Максимизировать среднее по H минус 3/2 дисперсии на пакетах из свободной кассы"""
    return _result(s, *_baseline(s))


def _credited_orders(s):
    """Разрешить текущую чистую выручку, сохранив оценку, заявки и потолки"""
    feed.validate(s)
    for q in product(*(range(limit + 1) for limit in s.limits)):
        packet = feed.order(s, q)
        # В стоимости счета продажа уже учтена. Меняется только расходуемый остаток
        credited = replace(packet, free=packet.free + packet.credit)
        if credited.ok:
            yield credited


def _with_proceeds(s):
    feed.validate(s)
    return _best(s, _credited_orders(s))
