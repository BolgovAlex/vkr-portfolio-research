"""Учет исполнений в опубликованных книгах R67"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r208 import feed


SIDES = ("buys", "sales")
COUNTS = ("submitted", "filled", "rejected", "partial")
AMOUNTS = ("shares", "notional", "turnover", "gap", "fee")
TOTALS = (*COUNTS, *AMOUNTS, "cost")
PARTS = ("common", "size", "one_sided", "opposite")


class _InputError(ValueError):
    def __init__(self, status, reason, key):
        super().__init__(f"{status} {reason}")
        self.result = {"status": status, "reason": reason, "key": key}


def _require(condition, reason, key, status="STOP"):
    if not condition:
        raise _InputError(status, reason, key)


def _money(amount):
    fraction = Fraction(amount)
    return int(fraction) if fraction.denominator == 1 else str(fraction)


def _ratio(numerator, denominator, scale=1):
    return str(Fraction(numerator * scale, denominator)) if denominator else None


@dataclass
class _Volume:
    shares: int = 0
    notional: int = 0
    turnover: int = 0
    gap: int = 0
    fee: int | Fraction = 0

    def add(self, trade, shares):
        if not shares:
            return
        self.shares += shares
        self.notional += shares * trade["m"]
        self.turnover += shares * trade["p"]
        signed = shares if trade["q"] > 0 else -shares
        self.gap += signed * (trade["p"] - trade["m"])
        self.fee += Fraction(shares * trade["fee"], abs(trade["q"]))

    def totals(self):
        return {name: _money(getattr(self, name)) for name in AMOUNTS} | {
            "cost": _money(self.gap + self.fee)
        }


def _price(value, key):
    _require(value is not None, "MISSING_PRICE", key, "UNKNOWN")
    _require(type(value) is int and value > 0, "PRICE", key)


def _movement(asset, key):
    if not asset["l"]:
        return 0
    _price(asset["m"], key)
    _price(asset["v"], key)
    return asset["l"] * (asset["v"] - asset["m"])


def _cost(asset):
    if asset is None or not asset["q"]:
        return 0
    return asset["q"] * (asset["p"] - asset["m"]) + asset["fee"]


def trading(c):
    """Вернуть оборот, отклонение от отметки и комиссию за один день"""
    by_side = {side: _Volume() for side in SIDES}
    counts = {side: Counter() for side in SIDES}
    movement = earned = 0
    for issue, asset in c["assets"].items():
        key = f'{c["id"]}/{issue}'
        h, l = asset["h"], asset["l"]
        sent, q, fee = asset["sent"], asset["q"], asset["fee"]
        _require(
            all(type(value) is int for value in (h, l, sent, q, fee))
            and min(h, l, fee) >= 0 and h + q == l,
            "HOLDINGS_OR_FEE", key,
        )
        _require(
            (q == 0 and asset["p"] is None and fee == 0)
            or (q * sent > 0 and abs(q) <= abs(sent)),
            "ORDER", key,
        )
        movement += _movement(asset, key)
        earned += asset["earned"]
        if not sent:
            continue
        side = "buys" if sent > 0 else "sales"
        counts[side]["submitted"] += 1
        counts[side]["filled"] += bool(q)
        counts[side]["rejected"] += not q
        counts[side]["partial"] += 0 < abs(q) < abs(sent)
        if q:
            _price(asset["m"], key)
            _price(asset["p"], key)
            by_side[side].add(asset, abs(q))

    sides = {
        side: {field: counts[side][field] for field in COUNTS} | by_side[side].totals()
        for side in SIDES
    }
    totals = {field: sum(sides[side][field] for side in SIDES) for field in TOTALS}
    _require(
        totals["fee"] == c["fee"] and earned == c["earned"]
        and movement - totals["gap"] == c["price_change"]
        and movement - totals["cost"] + earned == c["nav"] - c["opening"]["nav"],
        "DAILY_RECONCILIATION", c["id"],
    )
    return {"status": "PASS", **totals, **sides}


def _with_rates(totals):
    notional = totals["notional"]
    return {
        **totals,
        "rate_status": "PASS" if notional else "UNKNOWN",
        "bp": {field: _ratio(totals[field], notional, 10000) for field in ("gap", "fee", "cost")},
    }


def _sum_days(days):
    def totals(rows):
        return _with_rates({field: sum(row[field] for row in rows) for field in TOTALS})

    return {
        "status": "PASS",
        "days": len(days),
        **totals(days),
        **{side: totals([row[side] for row in days]) for side in SIDES},
    }


def _day_net(c):
    return c["nav"] - c["opening"]["nav"]


def _issue_net(c, issue):
    asset = c["assets"].get(issue)
    if asset is None:
        return 0
    return _movement(asset, c["id"]) - _cost(asset) + asset["earned"]


def _largest(values, denominator):
    ranked = min(values, key=lambda key: (-abs(values[key]), key), default=None)
    if ranked is None or not values[ranked]:
        return None
    expense = values[ranked]
    return {"key": ranked, "cost_delta": expense, "cost_bp": _ratio(expense, denominator, 10000)}


def _match_day(left, right, parts, common, patterns, issue_cost):
    first, second = left["assets"], right["assets"]
    traded = {issue for assets in (first, second) for issue, a in assets.items() if a["q"]}
    day_cost = 0
    for issue in sorted(traded):
        a, b = first.get(issue), second.get(issue)
        x, y = (a["q"] if a else 0), (b["q"] if b else 0)
        difference = _cost(a) - _cost(b)
        issue_cost[issue] += difference
        day_cost += difference

        if x and y:
            _require(
                left["signal"] == right["signal"] and a["m"] == b["m"],
                "DIFFERENT_MARK", f'{left["date"]}/{issue}',
            )
        if x * y > 0:
            matched = min(abs(x), abs(y))
            side = "buys" if x > 0 else "sales"
            common[side]["shares"] += matched
            common[side]["notional"] += matched * a["m"]
            patterns["same_size" if x == y else "different_size"] += 1
            parts["common"][0].add(a, matched)
            parts["common"][1].add(b, matched)
            parts["size"][0].add(a, abs(x) - matched)
            parts["size"][1].add(b, abs(y) - matched)
        else:
            name = "opposite" if x and y else "one_sided"
            patterns[name] += 1
            parts[name][0].add(a, abs(x))
            parts[name][1].add(b, abs(y))
    return day_cost


def _coverage(common, left, right):
    return {
        **common,
        **{
            f"{field}_fraction": {
                "left": _ratio(common[field], left[field]),
                "right": _ratio(common[field], right[field]),
            }
            for field in ("shares", "notional")
        },
    }


def _comparison(pairs, left_total, right_total):
    parts = {name: (_Volume(), _Volume()) for name in PARTS}
    common = {side: {"shares": 0, "notional": 0} for side in SIDES}
    patterns, issue_cost = Counter(), Counter()
    day_cost = {}
    for left, right in pairs:
        _require(left["phase"] == right["phase"], "DIFFERENT_PHASE", left["date"])
        day_cost[left["date"]] = _match_day(left, right, parts, common, patterns, issue_cost)

    cost = left_total["cost"] - right_total["cost"]
    denominator = left_total["notional"] + right_total["notional"]
    reconciliation = all(
        sum(getattr(amounts[index], field) for amounts in parts.values()) == total[field]
        for index, total in enumerate((left_total, right_total)) for field in AMOUNTS
    )
    _require(
        reconciliation and sum(day_cost.values()) == sum(issue_cost.values()) == cost,
        "COST_RECONCILIATION", pairs[0][0]["date"],
    )

    beginning, ending = pairs[0], pairs[-1]
    opening = beginning[0]["opening"]["nav"] - beginning[1]["opening"]["nav"]
    closing = ending[0]["nav"] - ending[1]["nav"]
    change = sum(_day_net(l) - _day_net(r) for l, r in pairs)
    _require(closing - opening == change, "NAV_CONTINUITY", beginning[0]["date"])

    decomposition = {}
    for name, (l, r) in parts.items():
        gap, fee = l.gap - r.gap, l.fee - r.fee
        decomposition[name] = {
            "left": l.totals(), "right": r.totals(),
            "gap_delta": _money(gap), "fee_delta": _money(fee),
            "cost_delta": _money(gap + fee), "cost_bp": _ratio(gap + fee, denominator, 10000),
        }
    common_total = {field: sum(common[side][field] for side in SIDES) for field in ("shares", "notional")}
    distinct = cost - Fraction(decomposition["common"]["cost_delta"])
    biggest_date, biggest_issue = _largest(day_cost, denominator), _largest(issue_cost, denominator)
    if biggest_date:
        for l, r in pairs:
            if l["date"] == biggest_date["key"]:
                biggest_date["nav_change_delta"] = _day_net(l) - _day_net(r)
                break
    if biggest_issue:
        issue = biggest_issue["key"]
        biggest_issue["nav_change_delta"] = sum(_issue_net(l, issue) - _issue_net(r, issue) for l, r in pairs)

    return {
        "status": "PASS",
        "days": len(pairs),
        "opening_nav_delta": opening,
        "closing_nav_delta": closing,
        "nav_change_delta": change,
        "movement_and_earned_delta": change + cost,
        "notional_delta": left_total["notional"] - right_total["notional"],
        "turnover_delta": left_total["turnover"] - right_total["turnover"],
        "gap_delta": left_total["gap"] - right_total["gap"],
        "fee_delta": left_total["fee"] - right_total["fee"],
        "cost_delta": cost,
        "cost_bp": _ratio(cost, denominator, 10000),
        "cost_rate_difference_bp": str(
            Fraction(left_total["bp"]["cost"]) - Fraction(right_total["bp"]["cost"]),
        ) if left_total["notional"] and right_total["notional"] else None,
        "rate_status": "PASS" if denominator else "UNKNOWN",
        "paired_nominal": denominator,
        "counts": {name: patterns[name] for name in ("same_size", "different_size", "one_sided", "opposite")},
        "overlap": {
            "total": _coverage(common_total, left_total, right_total),
            **{side: _coverage(common[side], left_total[side], right_total[side]) for side in SIDES},
        },
        "parts": decomposition,
        "distinct_cost_delta": _money(distinct),
        "distinct_cost_bp": _ratio(distinct, denominator, 10000),
        "largest_date": biggest_date,
        "largest_issue": biggest_issue,
    }


def _result(fn, *args):
    try:
        return fn(*args)
    except _InputError as exc:
        return exc.result


def _blocked(results):
    failures = [row for row in results if row["status"] != "PASS"]
    if failures:
        return next((row for row in failures if row["status"] == "STOP"), failures[0])
    return None


def study():
    """Сравнить три пары книг на общем календаре без нового прогона"""
    days = list(feed.cases())
    cases = {c["id"]: _result(trading, c) for c in days}
    _require(len(cases) == len(days), "DUPLICATE_DAY", None)
    books = {}
    comparisons = {}
    for book in feed.BOOKS:
        for window in feed.WINDOWS:
            rows = [
                cases[c["id"]] for c in days
                if c["book"] == book and (window == feed.ALL or c["phase"] == window)
            ]
            books[f"{book}/{window}"] = _blocked(rows) or _sum_days(rows)

    for pair in feed.PAIRS:
        matching = list(feed.matched(pair))
        l, r = pair.split("-")
        for window in feed.WINDOWS:
            pairs = [(a, b) for a, b in matching if window == feed.ALL or a["phase"] == window]
            left, right = books[f"{l}/{window}"], books[f"{r}/{window}"]
            blocked = _blocked((left, right))
            if not pairs:
                blocked = {"status": "UNKNOWN", "reason": "EMPTY_WINDOW"}
            comparisons[f"{pair}/{window}"] = blocked or _result(_comparison, pairs, left, right)
    failure = _blocked(comparisons.values())
    return {
        "cases": cases,
        "summary": {
            "status": failure["status"] if failure else "PASS",
            "units": {
                "money": "micro_USD", "bp": "basis_points", "fraction": "unit_fraction",
                "book_bp_base": "book_signal_notional", "pair_bp_base": "sum_of_both_signal_notionals",
            },
            "books": books, "pairs": comparisons,
        },
    }
