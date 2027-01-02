"""Точные пороги потери знака на сохраненных исполнениях R67"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r209 import feed


MODELS = ("uniform", "independent", "shared")


class _InputError(ValueError):
    def __init__(self, status, reason, key=None):
        super().__init__(f"{status} {reason}")
        self.status = status
        self.reason = reason
        self.key = key


@dataclass(frozen=True)
class _Group:
    key: str
    row: dict
    left_cost: int
    right_cost: int
    directed: int
    leader_cost: int
    leader_cap: int


def _groups(c, leader):
    for key, g in c["groups"].items():
        p, d, qty, limits = g.get("p"), g["d"], g["qty"], g.get("limits")
        if p is None or limits is None or any(limits.get(book) is None for book in qty):
            raise _InputError("UNKNOWN", "MISSING_PRICE_OR_LIMIT", key)
        if (
            type(p) is not int or p <= 0 or type(d) is not int or d not in (-1, 1)
            or not qty or any(type(q) is not int or q <= 0 for q in qty.values())
            or any(type(limits[book]) is not int for book in qty)
            or not (c["left"] in qty or c["right"] in qty)
        ):
            raise _InputError("STOP", "GROUP", key)
        caps = {book: d * (limits[book] - p) for book in qty}
        if min(caps.values()) < 0 or type(g.get("cap")) is not int or g["cap"] != min(caps.values()):
            raise _InputError("STOP", "LIMIT", key)
        unit = feed.unit(g)
        yield _Group(
            key, g, unit * qty.get(c["left"], 0), unit * qty.get(c["right"], 0),
            c["direction"] * feed.coefficient(c, g), unit * qty.get(leader, 0), caps.get(leader, 0),
        )


def _terms(groups, model):
    for g in groups:
        if model == "independent":
            yield g.row["p"], g.leader_cap, g.leader_cost
        else:
            coefficient = g.directed if model == "uniform" else max(0, g.directed)
            yield g.row["p"], g.row["cap"], coefficient


def _sweep(start, terms):
    """Перейти через все различные точные ставки, объединяя равные"""
    events = Counter()
    for price, cap, coefficient in terms:
        if coefficient:
            for t in range(1, cap + 1):
                events[Fraction(10000 * t, price)] += coefficient

    margin = minimum = start
    minimum_bp = "0"
    losses, recoveries = [], []
    rises, falls = 0, 0
    for bp, loss in sorted(events.items()):
        before = margin
        margin -= loss
        if margin < minimum:
            minimum, minimum_bp = margin, str(bp)
        rises += margin > before
        falls += margin < before
        if (before > 0) != (margin > 0):
            transition = {"bp": str(bp), "margin_before": before, "margin_at": margin}
            (losses if before > 0 else recoveries).append(transition)

    first = losses[0] if losses else None
    return {
        "status": "CROSS" if first else "NO_CROSS",
        "threshold_bp": first["bp"] if first else None,
        "margin_before": first["margin_before"] if first else None,
        "margin_at": first["margin_at"] if first else None,
        "min_margin": minimum,
        "min_margin_bp": minimum_bp,
        "terminal_margin": margin,
        "rise_events": rises,
        "fall_events": falls,
        "losses": losses,
        "recoveries": recoveries,
    }


def _shift(c, groups, leader, model, bp, witness=False):
    left_cost = right_cost = 0
    steps = {}
    for g in groups:
        if model == "independent":
            ticks = feed.ticks(g.row, bp, leader) if g.leader_cost else 0
            if c["direction"] > 0:
                left_cost += g.left_cost * ticks
            else:
                right_cost += g.right_cost * ticks
        else:
            ticks = feed.ticks(g.row, bp) if model == "uniform" or g.directed > 0 else 0
            left_cost += g.left_cost * ticks
            right_cost += g.right_cost * ticks
        if witness and ticks:
            steps[g.key] = ticks
    loss = c["direction"] * (left_cost - right_cost)
    return abs(c["delta"]) - loss, left_cost, right_cost, steps


def _rate(value, nominal):
    return str(Fraction(value * 10000, nominal)) if nominal else None


def _amounts(c, nominal, result):
    margin, left, right, _ = result
    total_nominal = sum(nominal.values())
    loss = abs(c["delta"]) - margin
    return {
        "margin": margin,
        "extra_cost": {c["left"]: left, c["right"]: right},
        "gross_extra_cost": left + right,
        "gross_cost_bp": _rate(left + right, total_nominal),
        "directed_loss": loss,
        "directed_loss_bp": _rate(loss, total_nominal),
    }


def _largest(values):
    key = min(values, key=lambda x: (-values[x], x), default=None)
    return {"key": key, "extra_loss": values[key]} if key is not None and values[key] > 0 else None


def _coupling(groups, leader, bp):
    """Потеря защиты общей цены относительно раздельного ухудшения"""
    by_date, by_issue, by_group = Counter(), Counter(), Counter()
    overlap = own_limit = 0
    for g in groups:
        if not g.leader_cost:
            continue
        common = feed.ticks(g.row, bp)
        separate = feed.ticks(g.row, bp, leader)
        overlap_loss = (g.leader_cost - max(g.directed, 0)) * common
        limit_loss = g.leader_cost * (separate - common)
        overlap += overlap_loss
        own_limit += limit_loss
        difference = overlap_loss + limit_loss
        by_date[g.row["date"]] += difference
        by_issue[g.row["security"]] += difference
        by_group[g.key] = difference
    return {
        "extra_loss": overlap + own_limit,
        "overlap": overlap,
        "own_limit": own_limit,
        "largest_date": _largest(by_date),
        "largest_issue": _largest(by_issue),
        "largest_group": _largest(by_group),
    }


def _calculate(c):
    delta, direction = c["delta"], c["direction"]
    if type(delta) is not int or type(direction) is not int or direction != (delta > 0) - (delta < 0):
        raise _InputError("STOP", "DIRECTION")
    if direction == 0:
        raise _InputError("UNKNOWN", "NO_STRICT_SIGN")
    leader = c["left"] if direction > 0 else c["right"]
    groups = list(_groups(c, leader))
    nominal = {
        book: sum(g.row["qty"].get(book, 0) * g.row["p"] * feed.CENT for g in groups)
        for book in (c["left"], c["right"])
    }

    result = {
        "status": "PASS",
        "delta": delta,
        "direction": direction,
        "leader": leader,
        "nominal": nominal,
        "paired_nominal": sum(nominal.values()),
    }
    for model in MODELS:
        profile = _sweep(abs(delta), _terms(groups, model))
        levels = {str(bp): _shift(c, groups, leader, model, bp) for bp in feed.LEVELS}
        profile["levels"] = {bp: value[0] for bp, value in levels.items()}
        profile["at_10"] = _amounts(c, nominal, levels["10"])

        bp = profile["threshold_bp"] or profile["min_margin_bp"]
        witness = _shift(c, groups, leader, model, Fraction(bp), witness=True)
        expected = profile["margin_at"] if profile["status"] == "CROSS" else profile["min_margin"]
        if witness[0] != expected:
            raise _InputError("STOP", "WITNESS")
        profile["steps_bp"] = bp
        profile["steps"] = witness[3]
        profile["witness_cost"] = _amounts(c, nominal, witness)
        if model == "independent":
            profile["steps_book"] = leader
        result[model] = profile

    at_10 = _coupling(groups, leader, 10)
    if at_10["extra_loss"] != result["shared"]["levels"]["10"] - result["independent"]["levels"]["10"]:
        raise _InputError("STOP", "COUPLING")
    result["coupling_at_10"] = at_10
    threshold = result["independent"]["threshold_bp"]
    result["coupling_at_independent_threshold"] = _coupling(groups, leader, Fraction(threshold)) if threshold else None
    return result


def controls(c):
    """Сравнить одновременный сдвиг и раздельное ухудшение книг"""
    try:
        return _calculate(c)
    except _InputError as exc:
        missing = {
            "status": "UNKNOWN", "threshold_bp": None, "margin_before": None, "margin_at": None,
            "levels": {str(bp): None for bp in feed.LEVELS},
        }
        return {
            "status": exc.status, "reason": exc.reason, "key": exc.key,
            **{model: missing.copy() for model in MODELS},
        }


def study():
    """Выполнить проверку в девяти заранее заданных случаях"""
    cases = {c["id"]: controls(c) for c in feed.cases()}
    status = "PASS"
    if any(entry["status"] == "STOP" for entry in cases.values()):
        status = "STOP"
    elif any(entry["status"] == "UNKNOWN" for entry in cases.values()):
        status = "UNKNOWN"
    summary = {}
    for key, c in cases.items():
        summary[key] = {"status": c["status"]}
        if c["status"] == "PASS":
            thresholds = {model: c[model]["threshold_bp"] for model in MODELS}
            summary[key].update({
                "strict_at_10": {model: c[model]["levels"]["10"] > 0 for model in MODELS},
                "strict_through_10": {
                    model: bp is None or Fraction(bp) > 10 for model, bp in thresholds.items()
                },
                "threshold_bp": thresholds,
                "uniform_recoveries": len(c["uniform"]["recoveries"]),
            })
    return {
        "cases": cases,
        "summary": {
            "status": status,
            "money_unit": "micro_USD",
            "price_stress_unit": "bp_of_execution_price",
            "cost_rate_basis": "combined_execution_notional",
            "main": "B-H/ALL",
            "by_case": summary,
        },
    }
