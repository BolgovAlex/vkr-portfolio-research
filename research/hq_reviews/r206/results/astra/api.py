"""R206. Верхняя граница совместимого оборота после открытия архивных цен"""

from fractions import Fraction
from itertools import combinations
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r206 import feed

TARGET = Fraction(19, 20)


def _ratio(amount, weight):
    return str(Fraction(amount, weight)) if weight else None


def _best(items, budget):
    # При положительном весе нулевая стоимость гарантирует включение
    free = tuple(k for k, item in items.items() if not item["u"])
    free_weight = sum(items[k]["v"] for k in free)
    choices = [k for k, item in items.items() if 0 < item["u"] <= budget]
    best = (-free_weight, 0, sorted(free))
    for size in range(1, len(choices) + 1):
        for take in combinations(choices, size):
            used = sum(items[k]["u"] for k in take)
            if used <= budget:
                volume = free_weight + sum(items[k]["v"] for k in take)
                best = min(best, (-volume, used, sorted(free + take)))
    negative_volume, used, selected = best
    return -negative_volume, used, selected


def optimum(c):
    """Точный максимум с известными ценами, отдельно для одного решения"""
    feed.require(c["signal"] < c["execution"], "порядок")
    feed.require(c["orders"].keys() == c["fills"].keys(), "состав")
    feed.require(c["budget"] == feed.allowance(c), "бюджет")
    rows = {r["security"]: r for r in feed.lines(c)}
    bounds = {k: feed.cap(row, 0) for k, row in rows.items()}
    items = {}
    for k, row in rows.items():
        item = feed.item(row)
        if item is not None:
            items[k] = item
    weight = sum(item["v"] for item in items.values())
    compatible, used, selected = _best(items, c["budget"])
    for k in selected:
        bounds[k] = rows[k]["price"]

    # Проверяем готовый набор цен, включая невыбранные строки и отказы
    feed.require(
        sorted(k for k, row in rows.items() if feed.compatible(row, bounds[k])) == selected,
        "достижимость",
    )
    feed.require(
        sum(feed.risk(row, bounds[k]) for k, row in rows.items()) == used <= c["budget"],
        "расход",
    )
    feed.require(
        sum(feed.reserve(row, bounds[k]) for k, row in rows.items()) <= c["reserve"] + c["slack"],
        "касса",
    )
    return {
        "weight": weight, "compatible": compatible, "share": _ratio(compatible, weight),
        "used": used, "selected": selected, "bounds": bounds,
        "excluded": sorted(items.keys() - set(selected)),
        "fills": len(items), "rejected": len(rows) - len(items),
        "subsets": 2 ** sum(0 < i["u"] <= c["budget"] for i in items.values()),
    }


def _common(p):
    """Проверка уже заданных общих пределов R205 до обращения к ответам"""
    limits = {k: o["common"] for k, o in p["orders"].items()}
    feed.require(
        p["slack"] >= 0
        and sum(feed.reserve(o, o["limit"]) for o in p["orders"].values()) == p["reserve"]
        and sum(feed.risk(o, o["common"]) for o in p["orders"].values()) <= p["budget"],
        "исходный резерв или общий предел",
    )
    return limits


def _comparison(c, limits):
    result = optimum(c)
    selected = set(result["selected"])
    common = added = dropped = 0
    for row in feed.lines(c):
        k = row["security"]
        item = feed.item(row)
        if item is None:
            continue
        if feed.compatible(row, limits[k]):
            common += item["v"]
            if k not in selected:
                dropped += item["v"]
        elif k in selected:
            added += item["v"]
    gain = result["compatible"] - common
    feed.require(gain == added - dropped >= 0, "общий предел")
    return {
        **result,
        "execution": c["execution"], "budget": c["budget"], "common_bp": c["common_bp"],
        "common_compatible": common, "common_share": _ratio(common, result["weight"]),
        "added": added, "dropped": dropped, "gain": gain,
        "loss": result["weight"] - result["compatible"],
    }


def _summary(rows):
    weight = sum(r["weight"] for r in rows)
    volume = sum(r["compatible"] for r in rows)
    common = sum(r["common_compatible"] for r in rows)
    return {
        "decisions": len(rows),
        "fills": sum(r["fills"] for r in rows),
        "rejected": sum(r["rejected"] for r in rows),
        "weight": weight, "compatible": volume, "share": _ratio(volume, weight),
        "loss": weight - volume,
        "status": "UNKNOWN" if not weight else "PASS" if volume >= TARGET * weight else "FAIL",
        "shortfall": str(max(0, TARGET - Fraction(volume, weight))) if weight else None,
        "common_compatible": common, "common_share": _ratio(common, weight),
        "added": sum(r["added"] for r in rows), "dropped": sum(r["dropped"] for r in rows),
        "gain": volume - common, "gain_share": _ratio(volume - common, weight),
    }


def study():
    plans = feed.plans()
    limits = {k: _common(p) for k, p in plans.items()}
    replies = feed.replies()
    feed.require(len(plans) == 36 and plans.keys() == replies.keys(), "состав пакетов")
    cases = {}
    books = {book: [] for book in feed.BOOKS}
    for key in sorted(plans):
        c = feed.combine(plans[key], replies[key])
        feed.require(key == c["id"] == c["book"] + "/" + c["signal"], "ключ")
        cases[key] = _comparison(c, limits[key])
        books[c["book"]].append(cases[key])
    reports = {}
    for book, rows in books.items():
        feed.require(len(rows) == 12, "сигналы книги")
        reports[book] = {
            **_summary(rows),
            "before_scenario": _summary([r for r in rows if r["execution"] < feed.FIRST_SCENARIO]),
            "scenario": _summary([r for r in rows if r["execution"] >= feed.FIRST_SCENARIO]),
        }
    statuses = {r["status"] for r in reports.values()}
    return {
        "cases": cases,
        "summary": {
            "budget_nav_bp": feed.LIMIT_BP, "required_share": str(TARGET),
            "status": "FAIL" if "FAIL" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS",
            "by_book": reports,
            "largest_loss": max(cases, key=lambda k: cases[k]["loss"]),
            "largest_gain": max(cases, key=lambda k: cases[k]["gain"]),
            "subsets": sum(r["subsets"] for r in cases.values()),
        },
    }
