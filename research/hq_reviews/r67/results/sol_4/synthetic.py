"""Проверки ценового обработчика только на общем вымышленном наборе"""

from copy import deepcopy
from decimal import Decimal

from adapter import control, prepare, price_slice, process


CASH = 100_000_000_000
CENT_MICRO = 10_000


def starting_account(example, day, model, stock):
    marks = {issue: example.price(issue, day) for issue in stock}
    return {"model": model, "date": day, "stock": stock.copy(), "marks_cents": marks,
            "cash_micro": CASH, "unsettled": [], "rights": [],
            "nav_micro": CASH + sum(q * marks[issue] * CENT_MICRO for issue, q in stock.items())}


def common(example, signal, day, account):
    return {"model": account["model"], "signal": signal, "date": day, "days": example.days.copy(), "account": account}


def call(handler, request):
    saved = deepcopy(request)
    answer = handler(request)
    if saved != request:
        raise ValueError("SYNTHETIC_REQUEST_MUTATED")
    return {"request": request, "response": answer}


def reference_actions(actions, pair, quantity):
    """Тестовая замена соседней функции только для заданного экземпляром события"""
    data = deepcopy(actions)
    target, = (row for row in data["events"] if row == pair["original"]["event"])
    if quantity > 0:
        target.update(pair["changes"]["event"])
    return data


def close_for(common_fields, prices, orders):
    return call(process, {"op": "close", **common_fields, "orders": orders, **prices})


def ledger_for(ledger, common_fields, orders, market, income):
    if (market["status"], income["status"]) != ("OK", "OK"):
        raise ValueError("SYNTHETIC_ADVANCE_WITH_UNRESOLVED_SOURCE")
    result = call(ledger, {"op": "advance", **common_fields, "orders": orders, "market": market, "income": income})
    if result["response"]["status"] != "OK":
        raise ValueError("SYNTHETIC_LEDGER_REJECTED")
    return result


def event_examples(example, rights, ledger):
    table, fixtures, example_close = [], {}, None
    for day, expected in sorted(example.cases.items()):
        signal, issue = (expected[field] for field in ("signal", "security_id"))
        actions, quotes, pair = example.inputs(signal, day)
        previous = example.days[example.days.index(day) - 1]
        held = starting_account(example, previous, "E", {issue: 10})
        empty = starting_account(example, previous, "C", {})
        proposed = prepare(quotes, pair, 10)
        neutral = prepare(quotes, pair, 0)
        applied_prices, unchanged_prices = proposed.get("data"), neutral.get("data")
        if (proposed["status"] != "OK" or neutral["status"] != "OK" or
                not isinstance(applied_prices, dict) or not isinstance(unchanged_prices, dict)):
            raise ValueError("SYNTHETIC_PREPARE_REJECTED")
        action_change = reference_actions(actions, pair, 10)
        action_zero = reference_actions(actions, pair, 0)
        scenarios = {
            "RAW_HELD": (held, quotes, actions, False),
            "PRICE_ONLY": (held, applied_prices, actions, True),
            "RIGHT_ONLY": (held, quotes, action_change, False),
            "BOTH_HELD": (held, applied_prices, action_change, True),
            "BOTH_ZERO": (empty, unchanged_prices, action_zero, False),
        }
        cases = {}
        for case, (account, prices, action_slice, applied) in scenarios.items():
            shared = common(example, signal, day, account)
            market = close_for(shared, prices, [])
            income = call(rights, {"op": "rights", **shared, **action_slice})
            m, i = market["response"], income["response"]
            advance = ledger_for(ledger, shared, [], m, i) if case in {"BOTH_HELD", "BOTH_ZERO"} else None
            if (m["status"], i["status"]) == ("OK", "OK") and advance is None:
                raise ValueError(f"{day}/{case}/MISSING_SYNTHETIC_ADVANCE")
            after = advance["response"]["account"] if advance else None
            table.append({
                "date": day, "signal": signal, "security_id": issue, "case": case, "model": account["model"],
                "shares_before": account["stock"].get(issue, 0), "price_applied": applied, "close_status": m["status"],
                "rights_status": i["status"], "used_close_cents": m.get("prices_cents", {}).get(issue),
                "rate_usd": pair["changes"]["event"]["cash_per_share_usd"] if case == "BOTH_HELD" else None,
                "scheduled": pair["changes"]["event"]["scheduled_date"] if case == "BOTH_HELD" else None,
                "earned_micro": i.get("earned_micro"), "cash_after_micro": after["cash_micro"] if after else None,
                "shares_after": after["stock"].get(issue, 0) if after else None,
                "nav_after_micro": after["nav_micro"] if after else None,
            })
            cases[case] = {"close": market, "rights": income, "advance": advance}
        altered = deepcopy(pair)
        altered["changes"]["close"]["admissible_close_usd"] = str(
            Decimal(altered["changes"]["close"]["admissible_close_usd"]) + Decimal("0.01")
        )
        target_removed = {**applied_prices, "closes": [row for row in applied_prices["closes"] if row["security_id"] != issue]}
        missing_mark = close_for(common(example, signal, day, held), target_removed, [])
        example_close = cases["BOTH_HELD"]["close"] if example_close is None else example_close
        fixtures[day] = {
            "pair": pair, "cases": cases, "tampered_single_price_field": {
                "pair": altered, "response": prepare(quotes, altered, 10)},
            "held_mark_missing": missing_mark,
        }
        if day == "2020-01-08":
            bystander = "SYN.002"
            altered_quotes = deepcopy(quotes)
            row = next(row for row in altered_quotes["closes"] if row["security_id"] == bystander)
            before = row["admissible_close_usd"]
            changes = {"source_close_usd": "500.00", "admissible_close_usd": "500.00"}
            row.update(changes)
            fixtures[day]["tampered_other_quote"] = {
                "security_id": bystander, "original_close_usd": before, "changes": changes,
                "responses_by_quantity": {str(quantity): prepare(altered_quotes, pair, quantity) for quantity in (0, 10)},
            }
    return table, fixtures, example_close


def sale_example(example, rights, ledger):
    month = 6
    signal = example.signals[month]
    days = example.windows[month]["days"][:4]
    issue = control.practice.IDS[15 + (month - 1) % 2]
    first = days[0]
    stock = starting_account(example, signal, "E", {issue: 10})
    quote = example.price(issue, first)
    order = {"security_id": issue, "held": 10, "change": -10, "limit_cents": quote, "required_exit": True}
    table, calls = [], []
    for day in days:
        actions, raw, pair = example.inputs(signal, day)
        if pair is not None:
            raise ValueError("UNEXPECTED_PAIR_IN_SALE_EXAMPLE")
        prices = price_slice(signal, day, raw["closes"], raw["execution"], raw["settlement"])
        if "status" in prices:
            raise ValueError("SYNTHETIC_PRICE_SLICE_REJECTED")
        requested = [order] if day == first else []
        shared = common(example, signal, day, stock)
        market = close_for(shared, prices, requested)
        income = call(rights, {"op": "rights", **shared, **actions})
        advance = ledger_for(ledger, shared, requested, market["response"], income["response"])
        after = advance["response"]["account"]
        fill = market["response"]["fills"][0] if requested else None
        table.append({
            "signal": signal, "date": day, "security_id": issue, "quantity_after": after["stock"].get(issue, 0),
            "model_price_cents": quote if requested else None, "filled_shares": fill["filled"] if fill else 0,
            "fee_micro": fill["fee_micro"] if fill else 0, "settlement_rows": len(prices["settlement"]),
            "first_open_after_t_plus_2": fill["release"] if fill else None,
            "cash_after_micro": after["cash_micro"], "pending_after_micro": sum(row["amount_micro"] for row in after["unsettled"]),
            "rights_after_micro": sum(row["amount_micro"] for row in after["rights"]),
            "paid_micro": advance["response"]["paid_micro"],
        })
        calls.append({"date": day, "close": market, "rights": income, "advance": advance})
        stock = after
    return table, calls


def run_examples():
    example = control.Example()
    rights = control.practice.kernel("sol_3")
    ledger = control.practice.kernel("sol_2")
    event_table, events, example_close = event_examples(example, rights, ledger)
    sale_table, sale = sale_example(example, rights, ledger)
    return {
        "summary": {"scope": "SYNTHETIC_ONLY", "event_dates": sorted(events), "sale_days": len(sale_table)},
        "example": example_close, "fixtures": {"scope": "SYNTHETIC_ONLY", "events": events, "sale": sale},
        "rows": {"synthetic_events.csv": event_table, "synthetic_settlement.csv": sale_table},
    }
