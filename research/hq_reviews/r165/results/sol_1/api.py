"""Округление вниз и точный допуск целых пакетов R165"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r165 import feed


STATUS = ("IDLE", "STOP", "EXIT", "PARTIAL", "FULL")
FIELDS = ("n", "pending", "more_safe", "rejected", "issue", "stocks", "changed")
DETAIL = (
    "direction", "cash", "direction_only", "composition_changed", "floor_more_safe",
    "sales_fee_added", "buy_fee_saved", "deferred_cost_saved", "first_rounding_cost",
    "capital_lower", "capital_equal", "capital_higher",
)
SWITCHES = ("floor_recovers", "floor_new_rejection", "step_gain_appears", "step_gain_disappears")


def _floor_review(variant):
    floor = variant["plans"]["FLOOR"]
    A, B = floor["A"], floor["B"]
    z, w, m = (variant[key] for key in ("z", "w", "m"))
    holdings = tuple(q * price for q, price in zip(floor["q"], z, strict=True))
    residue = tuple(A * weight - v for weight, v in zip(w, holdings, strict=True))
    feed.require(all(0 <= r < price for r, price in zip(residue, z, strict=True)), "Округление цели")

    trades = tuple(A * weight - old * price for weight, old, price in zip(w, m, z, strict=True))
    P = sum((max(0, trade) for trade in trades), feed.ZERO)
    sold = variant["e"] + sum((max(0, -trade) for trade in trades), feed.ZERO)
    cash = variant["cash"]
    deferred = max(0, (1 + feed.F) * P - cash)
    rounded_pay = (1 + feed.F) * floor["P"]
    proportional_deferred = max(0, rounded_pay - cash)
    parts = {
        "sales_fee_added": feed.F * (floor["sold"] - sold),
        "buy_fee_saved": feed.F * (P - floor["P"]),
        "deferred_cost_saved": feed.S * (deferred - proportional_deferred),
        "first_rounding_cost": feed.S * (min(cash, rounded_pay) - (1 + feed.F) * floor["P1"]),
    }
    feed.require(
        all(value >= 0 for value in parts.values())
        and A == 1 - feed.F * (P + sold) - feed.S * deferred
        and A - B == parts["sales_fee_added"] - parts["buy_fee_saved"]
        - parts["deferred_cost_saved"] + parts["first_rounding_cost"],
        "Разложение изменения капитала",
    )

    direction = any(v > B * weight for v, weight in zip(holdings, w, strict=True))
    min_margin = min((r / weight for r, weight in zip(residue, w, strict=True) if weight), default=None)
    feed.require(direction == (min_margin is not None and A - B > min_margin), "Граница направления")
    issue = any(v > B * feed.ISSUE for v in holdings)
    stocks = sum(holdings, feed.ZERO) > B * feed.STOCK
    short = min(floor["before"], floor["after"]) < 0
    feed.require(floor["ok"] == (not direction and not short) and
                 (direction or not (issue or stocks)), "Допуск FLOOR")

    return dict(direction=direction, issue=issue, stocks=stocks, cash=short,
                direction_only=direction and not (issue or stocks or short)), parts


def _variant(variant):
    step, safe, floor = (variant["plans"][name] for name in ("STEP", "SAFE", "FLOOR"))
    feed.require(
        step["ok"] and safe["ok"] and all(a >= b for a, b in zip(step["q"], safe["q"], strict=True)),
        "Порядок STEP и SAFE",
    )
    flags, parts = _floor_review(variant)
    if floor["ok"]:
        feed.require(
            all(a >= b >= c for a, b, c in zip(step["q"], floor["q"], safe["q"], strict=True)),
            "Порядок допустимого FLOOR",
        )
    f = {
        "n": 1,
        "pending": step["P2"] > 0,
        "more_safe": step["q"] != safe["q"],
        "rejected": not floor["ok"],
        "issue": flags["issue"],
        "stocks": flags["stocks"],
        "changed": floor["ok"] and floor["q"] != step["q"],
    }
    detail = {
        **{key: flags[key] for key in ("direction", "cash", "direction_only")},
        "composition_changed": floor["ok"] and any(
            (a > 0) != (b > 0) for a, b in zip(step["q"], floor["q"], strict=True)
        ),
        "floor_more_safe": floor["ok"] and floor["q"] != safe["q"],
        **{key: value > 0 for key, value in parts.items()},
        "capital_lower": floor["B"] < floor["A"],
        "capital_equal": floor["B"] == floor["A"],
        "capital_higher": floor["B"] > floor["A"],
    }
    return f, detail


def _summaries(rows):
    results = {
        book: {status: {size: dict.fromkeys(FIELDS, 0) for size in feed.SIZES} for status in feed.USABLE}
        for book in feed.BOOKS
    }
    details = {
        book: {status: {size: dict.fromkeys(DETAIL, 0) for size in feed.SIZES} for status in feed.USABLE}
        for book in feed.BOOKS
    }
    coverage = {book: dict.fromkeys(STATUS, 0) for book in feed.BOOKS}
    clipped = {book: dict.fromkeys(feed.USABLE, 0) for book in feed.BOOKS}
    switches = {book: {status: dict.fromkeys(SWITCHES, 0) for status in feed.USABLE}
                for book in feed.BOOKS}

    for row in rows:
        book, status = row["book"], row["status"]
        coverage[book][status] += 1
        if status not in feed.USABLE:
            continue
        clipped[book][status] += bool(row["clipped"])
        variants = {}
        for size in feed.SIZES:
            fields, details_at_size = _variant(row["variants"][size])
            variants[size] = fields
            for key, value in fields.items():
                results[book][status][size][key] += int(value)
            for key, value in details_at_size.items():
                details[book][status][size][key] += int(value)

        small, large = variants["10000"], variants["100000"]
        changes = switches[book][status]
        changes["floor_recovers"] += small["rejected"] and not large["rejected"]
        changes["floor_new_rejection"] += large["rejected"] and not small["rejected"]
        changes["step_gain_appears"] += large["more_safe"] and not small["more_safe"]
        changes["step_gain_disappears"] += small["more_safe"] and not large["more_safe"]

    return results, {"coverage": coverage, "clipped": clipped, "rounding": details, "capital_switches": switches}


def rounding(rows):
    """Вернуть согласованные счетчики для каждой книги, статуса и размера счета"""
    return _summaries(rows)[0]
