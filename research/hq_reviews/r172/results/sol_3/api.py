"""Пределы общей покупки и месячный хвост пар R172"""

from fractions import Fraction as Q
from itertools import combinations, product
from math import ceil

from r172 import feed

CAUSES = ("size", "equity", "name", "es")
ES_FIELDS = ("es_left", "es_right", "es_diff")


def tail_contributions(losses):
    """Точные вклады исходных месяцев в ES95, с равной массой на касании"""
    losses = tuple(losses)
    feed.require(bool(losses), "STOP_EMPTY_TAIL")
    mass = Q(len(losses), 20)
    boundary = sorted(losses, reverse=True)[ceil(mass) - 1]
    above = sum(loss > boundary for loss in losses)
    tied = sum(loss == boundary for loss in losses)
    tie_weight = (mass - above) / tied
    return tuple(
        loss / mass if loss > boundary
        else tie_weight * loss / mass if loss == boundary
        else feed.ZERO
        for loss in losses
    )


def _difference(left, right):
    return tuple(a - b for a, b in zip(left, right, strict=True))


def _supported(values):
    return feed.support(tuple(values)) >= 5


def _compatible(left, right):
    return all(
        _supported(_difference(a, b)) for a, b in product(left, right)
    )


def _public_tails(columns):
    safe = {
        pair for pair, group in columns.items()
        if all(_supported(col) for col in group)
        and all(_supported(_difference(a, b)) for a, b in combinations(group, 2))
    }
    controls = {"BM", "HM"}
    if "BH" in safe:
        for pair in controls & safe:
            if not _compatible(columns["BH"], columns[pair]):
                safe.remove(pair)
    if controls <= safe:
        compatible = _compatible(columns["BM"], columns["HM"])
        if "BH" in safe:
            compatible = compatible and _supported(
                bh + hm - bm for bh, bm, hm in zip(
                    columns["BH"][2], columns["BM"][2], columns["HM"][2], strict=True
                )
            )
        if not compatible:
            safe -= controls

    return {
        pair: {
            field: float(round(10_000 * sum(col, feed.ZERO), 6)) if pair in safe else None
            for field, col in zip(ES_FIELDS, group, strict=True)
        }
        for pair, group in columns.items()
    }


def _binding(books, plan):
    amount = plan["amount"]
    fee = feed.F * amount
    cap = 1 - fee
    cash = plan["cash"]
    feed.require(
        0 <= amount == min(book["limit"] for book in books)
        and fee == plan["fee"]
        and cap > 0 and cash == cap - amount >= cap / 5,
        "STOP_CASH_BALANCE",
    )
    for book, v, es in zip(books, plan["v"], plan["es"], strict=True):
        feed.require(
            amount <= book["s"]
            and tuple(amount * w for w in book["w"]) == v
            and sum(v, feed.ZERO) == amount
            and 10 * max(v, default=feed.ZERO) <= cap
            and es == amount * (book["rho"] + feed.F) <= feed.BUDGET,
            "STOP_PORTFOLIO_LIMIT",
        )
    reasons = {
        cause for book in books for cause in CAUSES if book["bounds"].get(cause) == amount
    }
    feed.require(bool(reasons), "STOP_BINDING")
    return reasons


def risk(rows):
    """Сводные счетчики и защищенные оценки в базисных пунктах капитала"""
    rows = tuple(rows)
    feed.require(rows and len({row["day"] for row in rows}) == len(rows), "STOP_CALENDAR")
    result, tails = {}, {}
    for pair in feed.PAIRS:
        group = feed.counts(rows, pair)
        group.update(binding=dict.fromkeys(CAUSES, 0), ties=0, risk_gt=0, risk_lt=0, risk_eq=0)
        left_losses, right_losses = [], []
        for row in rows:
            plan = row["pairs"][pair]
            left, right = plan["g"]
            left_losses.append(1 - left)
            right_losses.append(1 - right)
            if row["ready"]:
                reasons = _binding(tuple(row["books"][key] for key in pair), plan)
                for cause in reasons:
                    group["binding"][cause] += 1
                group["ties"] += len(reasons) > 1
                a, b = plan["es"]
                group["risk_gt"] += a > b
                group["risk_lt"] += a < b
                group["risk_eq"] += a == b
        group["hits_left"] = sum(loss >= feed.BUDGET for loss in left_losses)
        group["hits_right"] = sum(loss >= feed.BUDGET for loss in right_losses)
        left = tail_contributions(left_losses)
        right = tail_contributions(right_losses)
        tails[pair] = (left, right, _difference(left, right))
        result[pair] = group

    for pair, public in _public_tails(tails).items():
        result[pair].update(public)
    return result
