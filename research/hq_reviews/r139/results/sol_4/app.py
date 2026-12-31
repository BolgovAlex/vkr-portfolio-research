"""Локальная программа ВКР на заданных долях и условных ценах"""

import argparse
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r139 import feed
from r139.results.sol_4.api import ticket

RESTRICTIONS = {"order_submission": "STOP", "execution": "UNKNOWN"}
CHECK_REASONS = {
    "funds": "CASH_LIMIT", "equity": "TOTAL_WEIGHT_LIMIT", "individual": "ISSUE_WEIGHT_LIMIT",
    "covered": "PRICE_KNOWN_TARGET", "frozen": "FROZEN_ABOVE_GOAL",
}


def decimal_or_fraction(value):
    """Точное десятичное представление, если оно конечно"""
    value = Fraction(value)
    denominator = value.denominator
    a = b = 0
    while denominator % 2 == 0:
        a += 1
        denominator //= 2
    while denominator % 5 == 0:
        b += 1
        denominator //= 5
    if denominator != 1:
        return str(value)
    places = max(a, b)
    if not places:
        return str(value.numerator)
    digits = str(int(abs(value) * 10 ** places)).zfill(places + 1)
    return ("-" if value < 0 else "") + digits[:-places] + "." + digits[-places:]


def request_data(request):
    if not isinstance(request, dict) or feed.amount(request["capital_usd"]) != feed.V:
        raise ValueError("CAPITAL")
    mode = request.get("mode", "lock")
    if mode not in feed.MODES:
        raise ValueError("MODE")
    positions = request["positions"]
    if not isinstance(positions, list) or not all(isinstance(item, dict) for item in positions):
        raise ValueError("POSITIONS")
    labels = [r["label"] for r in positions]
    if not all(isinstance(s, str) and s.strip() and s == s.strip() for s in labels) or len(set(labels)) != len(labels):
        raise ValueError("LABELS")
    return mode, labels, feed.candidate(
        [r["c"] for r in positions], request["e"], [r["w"] for r in positions], [r["price"] for r in positions],
    )


def stopped(reasons, mode=None):
    result = {"status": "STOP", "reasons": list(reasons), "restrictions": RESTRICTIONS.copy()}
    return result if mode is None else result | {"mode": mode}


def rejection(s, mode):
    if mode == "complete" and s["group"] != "complete":
        return ("MISSING_REQUIRED_PRICE",)
    if mode == "skip" and s["held"]:
        return ("MISSING_OLD_PRICE",)
    return tuple(CHECK_REASONS[key] for key, passed in feed.checks(s).items() if not passed)


def cash_display(s):
    v = {i: s["prices"][i] * s["target"][i] / feed.V for i in s["known"]}
    buy = feed.total(max(feed.Z, v[i] - s["k"][i]) for i in s["known"])
    sales = s["e"] + feed.total(max(feed.Z, s["k"][i] - v[i]) for i in s["known"])
    paid = (1 + feed.BUY) * buy
    pending = (1 - feed.SELL) * sales
    nav = 1 - feed.BUY * buy - feed.SELL * sales
    lower = s["C"] - paid
    if lower + s["X"] + pending + feed.total(v.values()) != nav:
        raise ValueError("LEDGER_BALANCE")
    values = dict(
        opening_low=s["C"], opening_high=s["C"] + s["X"], paid=paid,
        free_low=lower, free_high=lower + s["X"], pending=pending, nav=nav,
    )
    return {f"{key}_usd": decimal_or_fraction(amount * feed.V) for key, amount in values.items()}


def evaluate(request):
    """Подготовить экран пользователя, сохраняя блокировку отказавшего пакета"""
    try:
        mode, labels, s = request_data(request)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return stopped(("INVALID_PORTFOLIO",))
    order = ticket(s, mode)
    if order["status"] == "STOP":
        return stopped(rejection(s, mode), mode)

    rows = []
    for i, label in enumerate(labels):
        price = s["prices"][i]
        state = "FROZEN" if i in s["held"] else "SKIPPED" if i in s["skipped"] else (
            "PRICED" if price is not None else "ZERO_POSITION"
        )
        rows.append({
            "label": label, "state": state,
            "price_usd": decimal_or_fraction(price) if price is not None else None,
            "before": s["before"][i], "target": s["target"][i], "signed_order": order["delta"][i],
        })
    return {
        "status": order["status"], "mode": mode, "capital_usd": feed.V,
        "buy_rows": order["buys"], "sell_rows": order["sells"], "rows": rows,
        "cash": cash_display(s), "forced_sale_mark_usd": decimal_or_fraction(s["e"] * feed.V),
        "restrictions": RESTRICTIONS.copy(),
    }


def file_result(path):
    try:
        with path.open(encoding="utf-8") as stream:
            return evaluate(json.load(stream, parse_float=Decimal))
    except (ValueError, OSError):
        return stopped(("INVALID_JSON_OR_FILE",))


def main():
    parser = argparse.ArgumentParser(description="Подготовка условных заявок по собственному JSON")
    parser.add_argument("portfolio", type=Path, help="Путь к JSON с капиталом 100000 USD")
    result = file_result(parser.parse_args().portfolio)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if "mode" not in result else 0


if __name__ == "__main__":
    raise SystemExit(main())
