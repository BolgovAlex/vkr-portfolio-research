"""R205. Совместимость сохраненных исполнений с ценовым бюджетом"""

from fractions import Fraction
from itertools import groupby
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r205 import feed

PRIMARY = 100
TARGET = Fraction(19, 20)


def _limits(orders, budgets):
    """На сигнале используем только исходные заявки"""
    return {
        b: {key: feed.boundary(o, b) for key, o in orders.items()}
        for b in budgets
    }


def _observed(c, limits):
    feed.require(c["orders"].keys() == c["fills"].keys(), "состав ответов")
    feed.require(c["signal"] < c["execution"], "порядок")
    for line in feed.lines(c):
        q, price, fee = line["q"], line["price"], line["fee"]
        sent, key = line["sent"], line["security"]
        feed.require(type(q) is int and min(0, sent) <= q <= max(0, sent), "объем")
        feed.require(type(fee) is int and fee >= 0, "комиссия")
        direction = 1 if sent > 0 else -1
        rate = None
        if not q:
            feed.require(price is None and fee == 0, "отказ")
        elif price is not None:
            feed.require(
                type(price) is int and direction * (price - line["limit"]) <= 0
                and fee == feed.FEE_BP * abs(q) * price,
                "цена или комиссия",
            )
            rate = feed.rate(line, price)
            for b, caps in limits.items():
                cap = caps[key]
                within = cap is not None and direction * (price - cap) <= 0
                feed.require(within == (rate <= b), "сетка и точная ставка")
        yield {
            "signal": c["signal"], "execution": c["execution"], "security": key,
            "side": "BUY" if sent > 0 else "SELL",
            "weight": abs(q) * line["m"] * feed.CENT, "rate": rate,
        }


def _coverage(rows, b):
    filled = [r for r in rows if r["weight"]]
    weight = sum(r["weight"] for r in filled)
    known = all(r["rate"] is not None for r in filled)
    good = [r for r in filled if r["rate"] <= b] if known else []
    compatible = sum(r["weight"] for r in good) if known else None
    share = Fraction(compatible, weight) if weight and compatible is not None else None
    return {
        "budget_bp": b, "weight": weight, "compatible": compatible,
        "share": str(share) if share is not None else None,
        "fills": len(filled), "rejected": len(rows) - len(filled),
        "compatible_fills": len(good) if known else None,
        "count_share": str(Fraction(len(good), len(filled))) if known and filled else None,
        "shortfall": str(max(0, TARGET - share)) if share is not None else None,
        "status": "UNKNOWN" if share is None else "PASS" if share >= TARGET else "FAIL",
    }


def coverage(c, b):
    """Один пакет после исполнения, оборот в миллионных USD по отметкам сигнала"""
    feed.require(type(b) is int and 0 <= b <= 10000, "бюджет")
    limits = _limits(c["orders"], (b,))
    return _coverage(list(_observed(c, limits)), b)


def _threshold(rows, *, curve=False):
    """Одна ступень на все исполнения с одинаковой точной ставкой"""
    filled = [r for r in rows if r["weight"]]
    if not filled or any(r["rate"] is None for r in filled):
        return {"status": "UNKNOWN", "min_bp": None, "min_integer_bp": None}
    filled.sort(key=lambda r: r["rate"])
    weight = sum(r["weight"] for r in filled)
    answer = {}
    steps = []
    count = mass = 0
    for rate, tied in groupby(filled, key=lambda r: r["rate"]):
        group = list(tied)
        block = sum(r["weight"] for r in group)
        before = mass
        mass += block
        count += len(group)
        if curve:
            steps.append({
                "rate_bp": str(rate), "group_weight": block, "group_fills": len(group),
                "cumulative_weight": mass, "share": str(Fraction(mass, weight)),
                "count_share": str(Fraction(count, len(filled))),
            })
        nonnegative = max(Fraction(0), rate)
        if "count_min_bp" not in answer and count >= TARGET * len(filled):
            answer["count_min_bp"] = str(nonnegative)
            answer["count_min_integer_bp"] = feed.ceiling(nonnegative.numerator, nonnegative.denominator)
        if before < TARGET * weight <= mass:
            answer.update({
                "status": "KNOWN", "min_bp": str(nonnegative),
                "min_integer_bp": feed.ceiling(nonnegative.numerator, nonnegative.denominator),
                "rate_bp": str(rate), "weight_before": before, "group_weight": block,
                "weight_through": mass, "weight_after": weight - mass,
                "share_before": str(Fraction(before, weight)),
                "share_through": str(Fraction(mass, weight)),
                "group": [{k: v for k, v in r.items() if k != "rate"} for r in group],
            })
    if curve:
        answer["cdf"] = steps
    return answer


def _profile(rows, *, curve=False):
    return {
        "budgets": {str(b): _coverage(rows, b) for b in feed.BUDGETS},
        "threshold": _threshold(rows, curve=curve),
    }


def _book(rows, signals):
    report = _profile(rows, curve=True)
    report["by_side"] = {
        side: _profile([r for r in rows if r["side"] == side])
        for side in ("BUY", "SELL")
    }
    report["by_phase"] = {
        "before_scenario": _profile([r for r in rows if r["execution"] < feed.FIRST_SCENARIO]),
        "scenario": _profile([r for r in rows if r["execution"] >= feed.FIRST_SCENARIO]),
    }
    omitted = {}
    for signal in signals:
        kept = [r for r in rows if r["signal"] != signal]
        omitted[signal] = {**_coverage(kept, PRIMARY), "threshold": _threshold(kept)}
    report["without_signal"] = omitted
    return report


def _joint(comparisons):
    """Общий бюджет должен удовлетворять каждой книге без объединения оборота"""
    statuses = {row["status"] for row, _ in comparisons}
    known = "UNKNOWN" not in statuses
    status = "FAIL" if "FAIL" in statuses else "PASS" if known else "UNKNOWN"
    levels = [Fraction(t["min_bp"]) for _, t in comparisons] if known else []
    return {
        "status": status,
        "min_bp": str(max(levels)) if known else None,
        "min_integer_bp": max(t["min_integer_bp"] for _, t in comparisons) if known else None,
    }


def study():
    plans = feed.plans()
    limits = {k: _limits(p["orders"], feed.BUDGETS) for k, p in plans.items()}
    replies = feed.replies()
    feed.require(len(plans) == 36 and plans.keys() == replies.keys(), "состав пакетов")
    cases = {}
    books = {book: [] for book in feed.BOOKS}
    signals = {book: set() for book in feed.BOOKS}
    for key, plan in sorted(plans.items()):
        c = feed.combine(plan, replies[key])
        book, signal = c["book"], c["signal"]
        feed.require(key == c["id"] == book + "/" + signal, "идентификатор")
        rows = list(_observed(c, limits[key]))
        cases[key] = _coverage(rows, PRIMARY)
        books[book].extend(rows)
        signals[book].add(signal)
    dates = sorted(signals[feed.BOOKS[0]])
    feed.require(len(dates) == 12 and all(sorted(s) == dates for s in signals.values()), "календарь")
    reports = {book: _book(rows, dates) for book, rows in books.items()}
    primary = _joint([(r["budgets"][str(PRIMARY)], r["threshold"]) for r in reports.values()])
    omitted = {}
    for date in dates:
        reduced = [r["without_signal"][date] for r in reports.values()]
        omitted[date] = _joint([(r, r["threshold"]) for r in reduced])
    return {
        "cases": cases,
        "summary": {
            "budget_bp": PRIMARY, "required_share": str(TARGET), **primary,
            "without_signal": omitted, "by_book": reports,
        },
    }
