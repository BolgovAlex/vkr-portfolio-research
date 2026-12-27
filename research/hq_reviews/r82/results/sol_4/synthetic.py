"""Проверки close на вымышленных ценах и ручных количествах штаба"""

import csv
import json
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from adapter import CENT_MICRO, FEE_BP, MODELS, OUTSIDE, START_MICRO, process


YEARS = ("2019", "2021")
TEST_LIMIT_CENTS = 1000
ROOT_REL = Path("research/hq_reviews/r82")


def require_equal(value, expected, key):
    if value != expected:
        raise ValueError(f"{key}: получено {value!r}, ожидалось {expected!r}")


def read_example(root, year):
    shared = root / ROOT_REL / "shared"
    with (shared / "calendar.csv").open(encoding="utf-8", newline="") as source:
        calendar = [row for row in csv.DictReader(source) if row["year"] == year]
    example = json.loads((shared / f"synthetic_{year}.json").read_bytes())
    require_equal((example["label"], example["year"]), ("SYNTHETIC", year), "example")
    return example, calendar


def order_rows(stock, desired):
    orders = []
    for issue in sorted(stock.keys() | desired.keys()):
        held = stock.get(issue, 0)
        change = desired.get(issue, 0) - held
        if change:
            orders.append({"security_id": issue, "held": held, "change": change,
                           "limit_cents": TEST_LIMIT_CENTS, "required_exit": issue not in desired})
    return orders


def expected_sale_dates(calendar, day):
    # Проверка прямым отсчетом двух расчетных дат и следующего торгового открытия
    later = [row for row in calendar if row["date"] > day]
    settlement_days = [row["date"] for row in later if row["settlement"] == "1"]
    if len(settlement_days) < 2:
        return OUTSIDE, OUTSIDE
    settlement = settlement_days[1]
    opening = next((row["date"] for row in later if row["date"] > settlement and row["trading"] == "1"), OUTSIDE)
    return settlement, opening


def exercise_year(example, calendar, model):
    """Входящие состояния из тестовых целей и кассы по уже проверенным продажам"""
    year = example["year"]
    trading = [row["date"] for row in calendar if row["trading"] == "1"]
    signals = [row["date"] for row in calendar if row["signal"] == "1"]
    require_equal(sorted(example["signals"]), signals, year)
    require_equal(sorted(example["sessions"]), trading[1:], year)
    require_equal((len(signals), len(trading) - 1), (12, 252), year)
    first_sessions = {frame["next_session"]: day for day, frame in example["signals"].items()}
    require_equal(len(first_sessions), len(signals), year)
    cash = START_MICRO
    stock, unsettled = {}, []
    timeline, probes = [], {}
    totals = Counter()
    signal = trading[0]
    for previous, day in zip(trading, trading[1:]):
        frame = example["sessions"][day]
        if previous in signals:
            signal = previous
        require_equal(frame["signal"], signal, day)
        require_equal(first_sessions.get(day), signal if previous == signal else None, day)
        first = previous == signal
        bounds = example["signals"][signal]
        if day > bounds["end"]:
            raise ValueError(f"Сессия выходит за конец окна {day}")
        desired = dict(stock)
        if first:
            desired = {issue: row["shares"] for issue, row in bounds["targets"].items() if row["shares"] > 0}
            require_equal(set(desired), set(bounds["active"]), day)
        orders = order_rows(stock, desired) if first else []
        if not (stock.keys() | desired.keys()) <= set(frame["ids"]):
            raise ValueError(f"В тестовой ленте нет заданного остатка или цели {day}")
        account = {
            "model": model, "date": previous, "stock": dict(stock),
            "marks_cents": dict.fromkeys(stock, TEST_LIMIT_CENTS), "cash_micro": cash,
            "unsettled": [dict(item) for item in unsettled], "rights": [],
            "nav_micro": cash + sum(item["amount_micro"] for item in unsettled)
            + sum(stock.values()) * TEST_LIMIT_CENTS * CENT_MICRO,
        }
        prices = {issue: frame["prices_cents"][issue] for issue in stock.keys() | {o['security_id'] for o in orders}}
        request = {"op": "close", "model": model, "year": year, "signal": signal, "date": day,
                   "synthetic": True, "account": account, "calendar": calendar, "orders": orders, "prices_cents": prices}
        response = process(request)
        require_equal(response.get("status"), "OK", (day, response))
        require_equal(response["prices_cents"], dict.fromkeys(prices, TEST_LIMIT_CENTS), day)
        require_equal(len(response["fills"]), len(orders), day)

        released = sum(item["amount_micro"] for item in unsettled if item["release"] == day)
        cash += released
        unsettled = [item for item in unsettled if item["release"] != day]
        if any(item["release"] != OUTSIDE and item["release"] <= day for item in unsettled):
            raise ValueError(f"Просроченная строка выручки {day}")
        settlement, opening = expected_sale_dates(calendar, day)
        bought, sold, fees, sale_net = 0, 0, 0, 0
        for order, fill in zip(orders, response["fills"], strict=True):
            change = order["change"]
            price = TEST_LIMIT_CENTS
            gross = abs(change) * price * CENT_MICRO
            fee = gross * FEE_BP // 10_000
            expected = {"security_id": order["security_id"], "change": change, "filled": change,
                        "price_cents": price, "fee_micro": fee, "required_exit": order["required_exit"],
                        "release": opening if change < 0 else None}
            require_equal(fill, expected, day)
            fees += fee
            if change > 0:
                bought += change
                cash -= gross + fee
            else:
                sold -= change
                sale_net += gross - fee
                unsettled.append({"security_id": fill["security_id"], "origin": day, "release": fill["release"],
                                  "amount_micro": gross - fee})
        pending = sum(item["amount_micro"] for item in unsettled)
        require_equal(cash + pending + sum(desired.values()) * TEST_LIMIT_CENTS * CENT_MICRO,
                      account["nav_micro"] - fees, day)
        totals.update(bought_shares=bought, sold_shares=sold, fees_micro=fees, sell_net_micro=sale_net,
                      released_micro=released, submitted=len(orders), required_exits=sum(o["required_exit"] for o in orders))
        totals["sessions"] += 1
        totals["sessions_with_orders"] += bool(orders)
        totals["dates_with_release"] += bool(released)
        timeline.append({"year": year, "model": model, "signal": signal, "date": day, "previous_close": previous,
                         "first_session": int(first), "orders": len(orders), "before_issues": len(stock),
                         "after_issues": len(desired), "buy_shares": bought, "sell_shares": sold,
                         "fees_micro": fees, "sale_net_micro": sale_net,
                         "sale_settlement": settlement if sold else "", "sale_available": opening if sold else "",
                         "released_micro": released, "pending_at_close_micro": pending, "status": "OK"})
        pair = (request, response)
        if previous == trading[0]:
            probes["initial"] = pair
        if previous == trading[1]:
            probes["after_fill"] = pair
        if day == signals[1]:
            probes["old_window_at_signal"] = pair
        if sold and "exit" not in probes:
            probes["exit"] = pair
        stock = desired
    require_equal((totals["bought_shares"], totals["sold_shares"], totals["fees_micro"]), (312, 176, 1_464_000), year)
    pending_at_end = sum(item["amount_micro"] for item in unsettled)
    require_equal(pending_at_end, 0, year)
    require_equal(totals["sell_net_micro"], totals["released_micro"], year)
    return timeline, {**totals, "sessions_without_orders": totals["sessions"] - totals["sessions_with_orders"],
                      "first_sale": probes["exit"][0]["date"],
                      "first_availability": next(row["date"] for row in timeline if row["released_micro"]),
                      "last_confirmed": timeline[-1]["date"], "proceeds_pending_at_end_micro": pending_at_end}, probes


def copy_and_price(base, issue, value):
    request = deepcopy(base)
    if value is None:
        del request["prices_cents"][issue]
    else:
        request["prices_cents"][issue] = value
    return request


def selected_fill(response, issue):
    return next(row for row in response["fills"] if row["security_id"] == issue)


def tick_checks(probes):
    rows = []
    for side, base_key, direction in (("BUY", "initial", 1), ("SELL", "exit", -1)):
        base, _ = probes[base_key]
        order = next(row for row in base["orders"] if (side == "BUY" and row["change"] > 0) or (side == "SELL" and row["required_exit"]))
        issue = order["security_id"]
        reference = base["prices_cents"][issue]
        for adverse_ticks in (-1, 0, 1):
            price = order["limit_cents"] + direction * adverse_ticks
            response = process(copy_and_price(base, issue, price))
            require_equal(response.get("status"), "OK", side)
            fill = selected_fill(response, issue)
            actual = order["change"] if adverse_ticks <= 0 else 0
            require_equal(fill["filled"], actual, (side, price))
            require_equal(fill["fee_micro"], 3 * price * abs(actual), (side, price))
            expected_release = expected_sale_dates(base["calendar"], base["date"])[1] if actual < 0 else None
            require_equal(fill["release"], expected_release, (side, price))
            bp = Decimal((price - reference) * 10_000) / Decimal(reference)
            rows.append({"year": base["year"], "date": base["date"], "security_id": issue, "side": side,
                         "reference_close_cents": reference, "limit_cents": order["limit_cents"], "price_cents": price,
                         "ticks_from_limit": price - order["limit_cents"], "shift_from_close_bp": f"{bp:.10f}",
                         "adverse_shift_bp": f"{direction * bp:.10f}", "requested": order["change"],
                         "filled": actual, "fee_micro": fill["fee_micro"], "available": fill["release"] or "",
                         "outcome": "FILLED" if actual else "LIMIT_REJECT",
                         "held_after": order["held"] + actual,
                         "next_decision_if_exit_unresolved": "STOP" if order["required_exit"] and not actual else ""})
    return rows


def negative_checks(probes):
    rows = []
    first, _ = probes["initial"]
    post, result_post = probes["after_fill"]
    exit_day, _ = probes["exit"]
    last, _ = probes["old_window_at_signal"]
    held = min(post["account"]["stock"])
    removed = next(row["security_id"] for row in exit_day["orders"] if row["required_exit"])

    def verify(case, request, status, key, reason, phase):
        before = deepcopy(request)
        response = process(request)
        require_equal(request, before, case)
        require_equal(response, {"status": status, "issues": [{"key": key, "reason": reason}]}, case)
        rows.append({"year": request["year"], "date": request.get("date", "UNKNOWN"), "signal": request["signal"],
                     "case": case, "phase": phase, "last_confirmed_close": before["account"]["date"],
                     "state_before": before["account"], "response": response})

    verify("held_quote_missing_after_fill", copy_and_price(post, held, None), "UNKNOWN", f"prices_cents/{held}",
           "CLOSE_PRICE_MISSING", "MARK_HELD")
    verify("required_exit_quote_missing", copy_and_price(exit_day, removed, None), "UNKNOWN", f"prices_cents/{removed}",
           "CLOSE_PRICE_MISSING", "LIMIT_AND_MARK_HELD")
    order = next(row for row in first["orders"] if row["change"] > 0)
    bought = order["security_id"]
    verify("buy_quote_missing", copy_and_price(first, bought, None), "UNKNOWN", f"prices_cents/{bought}",
           "CLOSE_PRICE_MISSING", "LIMIT_BUY")
    request = deepcopy(exit_day)
    sell = next(row for row in request["orders"] if row["security_id"] == removed)
    sell["change"] = -sell["held"] - 1
    verify("sell_above_holdings", request, "STOP", f"orders/{removed}", "ZERO_ORDER_OR_SELL_ABOVE_HOLDING", "ORDER")
    request = deepcopy(last)
    request["signal"] = request["date"]
    verify("same_day_new_signal", request, "STOP", "signal", "STALE_OR_FUTURE_SIGNAL", "WINDOW")
    request = deepcopy(post)
    del request["date"]
    verify("request_date_missing", request, "UNKNOWN", "date", "MISSING_DATE", "WINDOW")
    request = deepcopy(post)
    request["calendar"].pop()
    verify("calendar_end_missing", request, "STOP", "calendar", "Календарь не доведен до конца года", "CALENDAR")
    request = deepcopy(first)
    request["synthetic"] = False
    verify("synthetic_flag_false", request, "STOP", "synthetic", "SYNTHETIC_INPUT_REQUIRED", "ADMISSION")
    request = deepcopy(first)
    request["prices_cents"]["TEST_NOT_IN_SYNTHETIC_NAMESPACE"] = TEST_LIMIT_CENTS
    verify("synthetic_flag_with_unadmitted_key", request, "STOP", "prices_cents", "SYNTHETIC_SECURITY_REQUIRED", "ADMISSION")
    request = deepcopy(post)
    request["prices_cents"]["CUSIP.ZZ0000099"] = "UNKNOWN"
    require_equal(process(request), result_post, "unneeded_quote_missing")
    rows.append({"year": request["year"], "date": request["date"], "signal": request["signal"],
                 "case": "unneeded_quote_missing", "phase": "MARK_HELD", "last_confirmed_close": request["date"],
                 "state_before": request["account"], "response": result_post})
    return rows


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_synthetic(root, out):
    timeline, cases, ticks, examples = [], [], [], []
    summary = {}
    for index, year in enumerate(YEARS, 1):
        example, calendar = read_example(root, year)
        summary[year] = {}
        for model in MODELS:
            rows, summary[year][model], probes = exercise_year(example, calendar, model)
            timeline.extend(rows)
            request, response = probes["exit"]
            examples.append({"case": index, "model": model, "op": "close", "request": request, "response": response})
            if model == "H":
                cases.extend(negative_checks(probes))
                ticks.extend(tick_checks(probes))
    write_csv(out / "synthetic_sessions.csv", timeline)
    write_csv(out / "synthetic_ticks.csv", ticks)
    write_json(out / "synthetic_cases.json", cases)
    write_json(out / "examples.json", examples)
    return {"scope": "SYNTHETIC_ONLY", "starts": summary, "calls_in_baseline": len(timeline),
            "tick_cases": len(ticks), "isolated_cases": len(cases),
            "isolated_statuses": dict(Counter(row["response"]["status"] for row in cases))}
