"""Одиночные препятствия и верхние границы совместимого оборота R206"""

from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys

reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r206 import feed


SIDES = ("BUY", "SELL")
TARGET = Fraction(19, 20)


def _fractional(items, budget):
    whole = sum(row["v"] for row in items if row["u"] == 0)
    fractional_piece = Fraction(0)
    remaining = Fraction(budget)
    partial = None
    ranked = sorted(
        (row for row in items if row["u"] > 0),
        key=lambda row: (Fraction(row["u"], row["v"]), row["security"]),
    )
    for row in ranked:
        if remaining >= row["u"]:
            whole += row["v"]
            remaining -= row["u"]
        elif remaining:
            take = remaining / row["u"]
            fractional_piece = take * row["v"]
            partial = {
                "security": row["security"], "side": row["side"],
                "u": row["u"], "v": row["v"], "take": str(take),
                "risk_used": str(remaining),
            }
            remaining = Fraction(0)
            break
        else:
            break
    return {
        "weight": str(whole + fractional_piece),
        "used": str(budget - remaining),
        "whole_prefix_weight": whole,
        "partial": partial,
    }


def _whole_half(items, budget):
    """Точный целый максимум для одной стороны при ее половине бюджета"""
    frontier = {0: (0, ())}
    for row in items:
        if row["u"] > budget:
            continue
        candidates = frontier.copy()
        for spent, (value, names) in frontier.items():
            cost = spent + row["u"]
            if cost > budget:
                continue
            current = candidates.get(cost)
            choice = value + row["v"], names + (row["security"],)
            if current is None or choice[0] > current[0]:
                candidates[cost] = choice
        frontier = {}
        highest = -1
        for spent, choice in sorted(candidates.items()):
            if choice[0] > highest:
                frontier[spent] = choice
                highest = choice[0]
    used = max(frontier)
    weight, names = frontier[used]
    return {"weight": weight, "used": used, "selected": list(names)}


def _scale_bp(amount, nav):
    return str(Fraction(amount * 10_000, nav))


def _side(items, budget, nav):
    weight = sum(row["v"] for row in items)
    risk = sum(row["u"] for row in items)
    unavailable = [row for row in items if row["u"] > budget]
    return {
        "weight": weight,
        "risk_all": risk,
        "risk_all_bp": _scale_bp(risk, nav),
        "impossible": sum(row["v"] for row in unavailable),
        "count_impossible": len(unavailable),
    }


def _items(c):
    try:
        replies, orders = c["fills"], c["orders"]
        feed.require(
            c["book"] in feed.BOOKS and c["signal"] < c["execution"] and replies.keys() == orders.keys(),
            "фаза или состав ответов",
        )
        feed.require(
            type(c["slack"]) is int and c["slack"] >= 0
            and sum(feed.reserve(o, o["limit"]) for o in orders.values()) == c["reserve"],
            "касса или исходный резерв",
        )
        rows = list(feed.lines(c))
    except KeyError:
        raise ValueError("UNKNOWN нет этапа или поля архива") from None

    items, rejected = [], 0
    for row in rows:
        sent, mark, limit = (row[k] for k in ("sent", "m", "limit"))
        feed.require(
            all(type(v) is int for v in (sent, mark, limit)) and sent != 0 and min(mark, limit) > 0,
            "заявка",
        )
        if row["q"] and (row["price"] is None or row["fee"] is None):
            raise ValueError("UNKNOWN нет цены или комиссии")
        term = feed.item(row)
        if term is None:
            rejected += 1
        else:
            items.append({
                "security": row["security"], "side": "BUY" if sent > 0 else "SELL",
                "sent": sent, "q": row["q"], "m": mark, "price": row["price"], **term,
            })
    return items, rejected


def obstacles(c):
    """Доказательные и условные границы для известного архивного пакета"""
    try:
        budget, nav = c["budget"], c["start"]
    except KeyError:
        raise ValueError("UNKNOWN нет бюджета или начального капитала") from None
    feed.require(type(budget) is int and budget == feed.allowance(c), "бюджет")
    items, rejected = _items(c)
    base = _side(items, budget, nav)
    affordable = [row for row in items if row["u"] <= budget]
    impossible = [row for row in items if row["u"] > budget]
    fractional = _fractional(items, budget)
    filtered = _fractional(affordable, budget)
    half = Fraction(budget, 2)
    by_side = {}
    for side in SIDES:
        items_side = [row for row in items if row["side"] == side]
        by_side[side] = _side(items_side, budget, nav) | {
            "half_fractional": _fractional(items_side, half),
            "half_whole": _whole_half(items_side, half),
        }

    split_fractional = sum(Fraction(row["half_fractional"]["weight"]) for row in by_side.values())
    split_whole = sum(row["half_whole"]["weight"] for row in by_side.values())
    feed.require(
        Fraction(filtered["weight"]) <= min(Fraction(fractional["weight"]), base["weight"] - base["impossible"])
        and split_whole <= split_fractional <= Fraction(fractional["weight"]),
        "вложенность границ",
    )
    return {
        "status": "PASS",
        "book": c["book"],
        "signal": c["signal"],
        "execution": c["execution"],
        "phase": "PLAN_CLOSE_3" if c["execution"] >= feed.FIRST_SCENARIO else "MODEL",
        "start": nav,
        "budget": budget,
        "rejected": rejected,
        "fills": len(items),
        **base,
        "singleton_bound": base["weight"] - base["impossible"],
        "impossible_rows": impossible,
        "zero_cost_weight": sum(row["v"] for row in items if row["u"] == 0),
        "fractional": fractional["weight"],
        "fractional_witness": fractional,
        "filtered_fractional": filtered["weight"],
        "filtered_witness": filtered,
        "by_side": by_side,
        "split": {"half_budget": str(half), "fractional": str(split_fractional), "whole": split_whole},
    }


def _top(weights):
    return [
        {"key": key, "weight": weight}
        for key, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0]))[:3]
    ]


def _totals(rows):
    weight = sum(row["weight"] for row in rows)
    metrics = {
        "singleton_bound": sum(row["singleton_bound"] for row in rows),
        "fractional": sum(Fraction(row["fractional"]) for row in rows),
        "filtered_fractional": sum(Fraction(row["filtered_fractional"]) for row in rows),
        "split_fractional": sum(Fraction(row["split"]["fractional"]) for row in rows),
        "split_whole": sum(row["split"]["whole"] for row in rows),
    }
    shares = {k: str(Fraction(v, weight)) if weight else None for k, v in metrics.items()}
    return {
        "packets": len(rows),
        "fills": sum(row["fills"] for row in rows),
        "refused": sum(row["rejected"] for row in rows),
        "weight": weight,
        "impossible": sum(row["impossible"] for row in rows),
        "count_impossible": sum(row["count_impossible"] for row in rows),
        "zero_cost_weight": sum(row["zero_cost_weight"] for row in rows),
        "nominal": {k: str(v) if isinstance(v, Fraction) else v for k, v in metrics.items()},
        "shares": shares,
        "rules_out_95": {k: Fraction(v) < TARGET if v is not None else None for k, v in shares.items()},
        "partial_packets": sum(row["fractional_witness"]["partial"] is not None for row in rows),
        "split_fractional_reduction": str(metrics["fractional"] - metrics["split_fractional"]),
    }


def _book_summary(cases):
    rows = list(cases.values())
    dates, securities = Counter(), Counter()
    leaders = []
    for key, row in cases.items():
        for item in row["impossible_rows"]:
            dates[row["execution"]] += item["v"]
            securities[item["security"]] += item["v"]
            leaders.append({"id": key, "execution": row["execution"], "budget": row["budget"], **item})
    highest = max(cases, key=lambda key: Fraction(cases[key]["risk_all_bp"]))
    return _totals(rows) | {
        "top_dates": _top(dates),
        "top_securities": _top(securities),
        "largest_impossible_rows": sorted(leaders, key=lambda r: (-r["v"], r["id"], r["security"]))[:3],
        "highest_risk_all": {"id": highest, "risk_all": cases[highest]["risk_all"], "bp": cases[highest]["risk_all_bp"]},
        "by_phase": {
            phase: _totals([r for r in rows if r["phase"] == phase])
            for phase in ("MODEL", "PLAN_CLOSE_3")
        },
        "by_side": {
            side: {
                "weight": sum(r["by_side"][side]["weight"] for r in rows),
                "impossible": sum(r["by_side"][side]["impossible"] for r in rows),
                "count_impossible": sum(r["by_side"][side]["count_impossible"] for r in rows),
                "half_whole": sum(r["by_side"][side]["half_whole"]["weight"] for r in rows),
            }
            for side in SIDES
        },
    }


def study():
    """Подсчитать границы по каждой книге с ее собственным знаменателем"""
    cases = {c["id"]: obstacles(c) for c in feed.cases()}
    per_book = {book: _book_summary({k: r for k, r in cases.items() if r["book"] == book}) for book in feed.BOOKS}
    rejects = any(result["rules_out_95"]["fractional"] for result in per_book.values())
    return {
        "cases": cases,
        "summary": {
            "limit_bp": feed.LIMIT_BP,
            "status_by_fractional": "FAIL" if rejects else "UNKNOWN",
            "by_book": per_book,
        },
    }
