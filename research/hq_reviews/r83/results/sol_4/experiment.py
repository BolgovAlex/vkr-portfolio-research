"""Условия зависимости от Close и точные тики на вымышленных заявках"""

from bisect import bisect_right
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction

from adapter import process


CENT_MICRO = 10_000
FEE_BP = 3
START_MICRO = 100_000 * 1_000_000
ISSUE = "CUSIP.ZZ0000001"
QUANTITY = 80
REFERENCES = (1000, 3725)
MODELS = ("H", "B", "M")


def require(match, message):
    if not match:
        raise ValueError(message)


def limit_at(reference, direction):
    if direction == 1:
        return (105 * reference) // 100
    return (95 * reference + 99) // 100


def usd(micro):
    return f"{Decimal(micro) / 1_000_000:.6f}"


def fake_request(calendar, signal, day, model, *, held=0, change=0, price: int | str = "UNKNOWN",
                 reference=1000, exit_required=False):
    """Исходный счет с заданным количеством, общей стоимостью 100 000 USD и без требований"""
    stock = {ISSUE: held} if held else {}
    account = {
        "date": signal, "model": model, "stock": stock,
        "marks_cents": dict.fromkeys(stock, reference),
        "cash_micro": START_MICRO - held * reference * CENT_MICRO,
        "nav_micro": START_MICRO, "unsettled": [], "rights": [],
    }
    orders = []
    if change:
        direction = 1 if change > 0 else -1
        orders = [{"security_id": ISSUE, "held": held, "change": change, "limit_cents": limit_at(reference, direction),
                   "required_exit": exit_required}]
    return {"op": "close", "model": model, "year": calendar[0]["year"], "signal": signal, "date": day,
            "synthetic": True, "account": account, "calendar": calendar, "orders": orders, "prices_cents": {ISSUE: price}}


def boundary(case, condition, request, response, success_reason, next_decision_blocked=False):
    status = response["status"]
    key, reason = (
        (f"prices_cents/{ISSUE}", success_reason) if status == "OK"
        else (response["issues"][0]["key"], response["issues"][0]["reason"])
    )
    held = request["account"]["stock"].get(ISSUE, 0)
    submitted = sum(row["change"] for row in request["orders"] if row["security_id"] == ISSUE)
    filled = sum(row["filled"] for row in response.get("fills", []) if row["security_id"] == ISSUE)
    fee = sum(row["fee_micro"] for row in response.get("fills", []) if row["security_id"] == ISSUE)
    return {"case": case, "year": request["year"], "model": request["model"], "signal": request["signal"],
            "date": request["date"], "op": request["op"], "key": key, "condition": condition, "status": status,
            "reason": reason, "last_confirmed": request["date"] if status == "OK" else request["account"]["date"],
            "held_before": held, "order_change": submitted, "close_cents": request["prices_cents"].get(ISSUE, "UNKNOWN"),
            "filled_change": filled if status == "OK" else "", "fee_usd": usd(fee) if status == "OK" else "",
            "held_after": held + filled if status == "OK" else "", "next_decision_blocked_by_exit": int(next_decision_blocked)}


def dependencies(calendar, signal, day, model):
    base = fake_request(calendar, signal, day, model)
    variations = {
        "no_position_or_order": (0, 0, False),
        "position_without_order": (QUANTITY, 0, False),
        "buy_without_position": (0, QUANTITY, False),
        "ordinary_sell_with_position": (QUANTITY, -QUANTITY, False),
        "required_exit_with_position": (QUANTITY, -QUANTITY, True),
    }
    price_cases = []
    for variant, (held, change, exit_required) in variations.items():
        request = deepcopy(base)
        changed = fake_request(calendar, signal, day, model, held=held, change=change, exit_required=exit_required)
        request.update(account=changed["account"], orders=changed["orders"])
        response = process(request)
        expected = ({"status": "OK", "prices_cents": {}, "fills": []} if not held and not change else
                    {"status": "UNKNOWN", "issues": [{"key": f"prices_cents/{ISSUE}", "reason": "CLOSE_PRICE_MISSING"}]})
        require(response == expected, f"{variant}: не совпал исход при пропуске")
        price_cases.append(boundary("missing_close", variant, request, response, "NO_REQUIRED_PRICE"))
        if not change:
            continue
        direction = 1 if change > 0 else -1
        request["prices_cents"][ISSUE] = request["orders"][0]["limit_cents"] + direction
        response = process(request)
        refused = {"security_id": ISSUE, "change": change, "filled": 0, "price_cents": request["prices_cents"][ISSUE],
                   "fee_micro": 0, "required_exit": exit_required, "release": None}
        require(response == {"status": "OK", "prices_cents": request["prices_cents"], "fills": [refused]},
                f"{variant}: не подтвержден отказ по известной цене")
        price_cases.append(boundary("known_outside_limit", variant, request, response, "LIMIT_REJECT", exit_required))
        if exit_required:
            price_cases.extend(after_required_refusal(request, response))
    closed_admission = deepcopy(base)
    closed_admission["synthetic"] = False
    response = process(closed_admission)
    require(response == {"status": "STOP", "issues": [{"key": "synthetic", "reason": "SYNTHETIC_INPUT_REQUIRED"}]},
            "Операция прошла без признака вымышленного случая")
    price_cases.append(boundary("admission", "synthetic_flag_false", closed_admission, response, ""))
    return price_cases


def after_required_refusal(request, response):
    trading = [row["date"] for row in request["calendar"] if row["trading"] == "1"]
    next_day = trading[bisect_right(trading, request["date"])]
    after = deepcopy(request)
    after["date"] = next_day
    after["account"]["date"] = request["date"]
    after["orders"] = []
    still_held = after["account"]["stock"][ISSUE] + response["fills"][0]["filled"]
    require(still_held == QUANTITY, "Обязательный выход отклонен, но остаток изменился")
    after["account"]["marks_cents"][ISSUE] = response["prices_cents"][ISSUE]
    after["account"]["nav_micro"] = after["account"]["cash_micro"] + still_held * CENT_MICRO * response["prices_cents"][ISSUE]
    after["prices_cents"][ISSUE] = REFERENCES[0]
    known = process(after)
    require(known == {"status": "OK", "prices_cents": {ISSUE: REFERENCES[0]}, "fills": []},
            "После отказа корректное закрытие остатка должно быть известно")
    result = [boundary("retained_after_required_exit", "next_day_mark_present", after, known, "HELD_REVALUED", True)]
    after["prices_cents"][ISSUE] = "UNKNOWN"
    missing = process(after)
    require(missing == {"status": "UNKNOWN", "issues": [{"key": f"prices_cents/{ISSUE}", "reason": "CLOSE_PRICE_MISSING"}]},
            "Следующая отсутствующая цена нужного остатка должна остановить закрытие")
    result.append(boundary("retained_after_required_exit", "next_day_mark_missing", after, missing, "", True))
    return result


def expected_release(calendar, day):
    later = [row for row in calendar if row["date"] > day]
    settlement = [row["date"] for row in later if row["settlement"] == "1"]
    if len(settlement) < 2:
        return "OUTSIDE"
    return next((row["date"] for row in later if row["date"] > settlement[1] and row["trading"] == "1"), "OUTSIDE")


def price_movement(calendar, signal, day, model):
    rows, boundaries = [], []
    for reference in REFERENCES:
        for direction, side in ((1, "buy"), (-1, "sell")):
            limit = limit_at(reference, direction)
            shifts = {"reference": reference, "last_allowed": limit, "first_refused": limit + direction}
            held = QUANTITY if side == "sell" else 0
            for condition, price in shifts.items():
                request = fake_request(calendar, signal, day, model, held=held, change=direction * QUANTITY,
                                       reference=reference, price=price)
                response = process(request)
                accepted = condition != "first_refused"
                filled = direction * QUANTITY if accepted else 0
                fee = FEE_BP * QUANTITY * price if accepted else 0
                release = expected_release(calendar, day) if filled < 0 else None
                expected = {"security_id": ISSUE, "change": direction * QUANTITY, "filled": filled,
                            "price_cents": price, "fee_micro": fee, "required_exit": False, "release": release}
                require(response == {"status": "OK", "prices_cents": {ISSUE: price}, "fills": [expected]},
                        f"{side} {reference} {condition}: неверный исход контрольного тика")
                adverse_ticks = direction * (price - reference)
                bp = Fraction(adverse_ticks * 10_000, reference)
                gross_loss = QUANTITY * adverse_ticks * CENT_MICRO
                fee_reference = FEE_BP * QUANTITY * reference
                incremental_fee = fee - fee_reference
                incremental_cost = gross_loss + incremental_fee
                net_at_reference = QUANTITY * reference * CENT_MICRO + direction * fee_reference
                gross_at_reference = QUANTITY * reference * CENT_MICRO
                rows.append({
                    "year": calendar[0]["year"], "model": model, "signal": signal, "date": day, "side": side,
                    "condition": condition, "reference_cents": reference, "limit_cents": limit, "price_cents": price,
                    "adverse_ticks": adverse_ticks, "adverse_bp_exact": str(bp),
                    "adverse_bp": f"{Decimal(bp.numerator) / Decimal(bp.denominator):.10f}",
                    "submitted_shares": QUANTITY, "filled_shares": abs(filled), "retained_shares": held + filled,
                    "status": "FILLED" if accepted else "LIMIT_REJECT", "available": release or "",
                    "charged_fee_usd": usd(fee), "fee_at_reference_usd": usd(fee_reference),
                    "gross_price_deterioration_usd": usd(gross_loss) if accepted else "",
                    "incremental_fee_usd": usd(incremental_fee) if accepted else "",
                    "incremental_cost_usd": usd(incremental_cost) if accepted else "",
                    "incremental_cost_fraction_of_capital": f"{Decimal(incremental_cost) / START_MICRO:.11f}" if accepted else "",
                    "refused_shares": QUANTITY if not accepted else 0,
                    "omitted_reference_notional_usd": usd(gross_at_reference) if not accepted else "",
                    "omitted_reference_payment_or_receipt_usd": usd(net_at_reference) if not accepted else "",
                    "omitted_reference_flow": ("BUY_PAYMENT" if direction == 1 else "SELL_RECEIPT") if not accepted else "",
                })
                if condition != "reference":
                    label = f"{side}_{reference}_{condition}"
                    boundaries.append(boundary("limit_ticks", label, request, response, "LIMIT_PASS" if accepted else "LIMIT_REJECT"))
    return rows, boundaries


def experiments(calendar):
    signals = [row["date"] for row in calendar if row["signal"] == "1"]
    signal = signals[1]
    day = next(row["date"] for row in calendar if row["date"] > signal and row["trading"] == "1")
    rows, boundaries = [], []
    for model in MODELS:
        boundaries.extend(dependencies(calendar, signal, day, model))
        tick_rows, tick_boundaries = price_movement(calendar, signal, day, model)
        rows.extend(tick_rows)
        boundaries.extend(tick_boundaries)
    return rows, boundaries
