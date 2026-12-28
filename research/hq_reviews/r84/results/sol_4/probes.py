"""Изолированные проверки close на двух учебных календарях R84"""

import importlib.util
from copy import deepcopy
from fractions import Fraction
from pathlib import Path


LOW, HIGH, OTHER = (f"CUSIP.ZZ{index:07d}" for index in (1, 2, 3))
START = 100_000 * 1_000_000
CENT = 10_000
FEE = 3


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Не загружен {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(match, message):
    if not match:
        raise ValueError(message)


def _order(code, held, change, limit, required_exit=False):
    return {"security_id": code, "held": held, "change": change, "limit_cents": limit, "required_exit": required_exit}


def _next_read(account, reply, date):
    """Входящая касса, позиции и выручка для следующего вызова close в пробе без прав"""
    stock = dict(account["stock"])
    cash = account["cash_micro"]
    unsettled = []
    released = 0
    for due in account["unsettled"]:
        if due["release"] == date:
            released += due["amount_micro"]
        else:
            unsettled.append(due)
    cash += released
    failed = []
    for fill in reply["fills"]:
        code, amount = fill["security_id"], fill["filled"]
        if amount:
            stock[code] = stock.get(code, 0) + amount
        elif fill["required_exit"]:
            failed.append(code)
        fee = fill["fee_micro"]
        gross = abs(amount) * CENT * fill["price_cents"]
        if amount > 0:
            cash -= gross + fee
        elif amount < 0:
            unsettled.append({"security_id": code, "origin": date, "release": fill["release"], "amount_micro": gross - fee})
    stock = {code: amount for code, amount in stock.items() if amount}
    marks = {code: reply["prices_cents"][code] for code in stock}
    nav = cash + sum(row["amount_micro"] for row in unsettled) + sum(amount * CENT * marks[code] for code, amount in stock.items())
    account = {"model": account["model"], "date": date, "nav_micro": nav, "cash_micro": cash,
               "stock": stock, "marks_cents": marks, "rights": [], "unsettled": unsettled}
    return {"status": "OK", "account": account, "fees_micro": sum(row["fee_micro"] for row in reply["fills"]),
            "released_micro": released, "failed_exits": failed}


def fixed_path(case, calendar, process, variant, model="H"):
    """Префикс только для проверки заданных заявок Sol 4"""
    check(case["label"] == "SYNTHETIC" and case["year"] == calendar[0]["year"], "Чужой учебный календарь")
    year = case["year"]
    signals = sorted(case["signals"])
    first = case["signals"][signals[0]]["next_session"]
    rollover = case["signals"][signals[1]]["next_session"]
    check(LOW in case["signals"][signals[0]]["active"] and LOW not in case["signals"][signals[1]]["active"],
          "Пробный выход должен совпадать со сменой состава")
    trading = [row["date"] for row in calendar if row["trading"] == "1"]
    limit_date = first if variant in ("no_orders", "existing_refusals_only") else trading[trading.index(rollover) + 4]
    account = {"model": model, "date": calendar[0]["date"], "nav_micro": START, "cash_micro": START,
               "stock": {}, "marks_cents": {}, "rights": [], "unsettled": []}
    path = {"year": year, "model": model, "status": "OK", "initial": account,
            "days": [], "issues": [], "calendar": calendar, "prefix": True}
    request_with_orders = {}
    high_price = 1000 if variant == "constant_close" else 4000
    for day in trading[1:]:
        if day > limit_date:
            break
        source = case["sessions"][day]
        signal = source["signal"]
        prices = dict(source["prices_cents"])
        prices[HIGH] = high_price
        observation = {"signal": signal, "ids": list(source["ids"]), "events": [], "prices_cents": prices}
        orders = []
        if day == first and variant == "existing_refusals_only":
            orders = [_order(OTHER, 0, 20, 999)]
        elif day == first and variant != "no_orders":
            orders = [_order(LOW, 0, 40, 1002), _order(HIGH, 0, 60, high_price + 4)]
        elif day == rollover:
            sold = 41 if variant == "oversell" else 40
            sale_limit = 1001 if variant == "required_exit_refused" else 998
            orders = [_order(LOW, 40, -sold, sale_limit, True), _order(HIGH, 60, -30, high_price - 4),
                      _order(OTHER, 0, 20, 999)]
            if variant == "missing_close":
                del prices[LOW]
        reserve = sum(row["change"] * row["limit_cents"] * (CENT + FEE) for row in orders if row["change"] > 0)
        needed = account["stock"].keys() | {order["security_id"] for order in orders}
        request = {"op": "close", "synthetic": True, "year": year, "model": model, "signal": signal, "date": day,
                   "calendar": calendar, "account": account, "orders": orders,
                   "prices_cents": {code: prices[code] for code in sorted(needed & prices.keys())}}
        reply = process(request)
        if reply["status"] != "OK":
            path.update(status=reply["status"], issues=reply["issues"], stop_op="close", stop_date=day)
            break
        if orders:
            request_with_orders[day] = request
        book = _next_read(account, reply, day)
        path["days"].append({"signal": signal, "date": day, "observation": observation,
                             "decision": {"status": "OK", "fixture": "FIXED_ORDERS_FOR_CLOSE"} if day in (first, rollover) else None,
                             "orders": orders, "reserve_micro": reserve,
                             "actions": {"status": "OK", "rights": [], "earned": [], "paid": [], "earned_micro": 0, "paid_micro": 0},
                             "close": reply, "day": book})
        account = book["account"]
    return path, request_with_orders


def _fill(response, code):
    return next(row for row in response["fills"] if row["security_id"] == code)


def _modified_price(row, shift):
    exact = row["close_cents"] * shift / CENT
    cents = exact.numerator // exact.denominator
    return row["close_cents"] + (cents if row["side"] == "buy" else -cents)


def tick_witnesses(analysis, requests, process):
    """Проверить пороги в отдельных вызовах с неизменным входящим счетом"""
    accepted = [row for row in analysis["orders"] if row["filled"]]
    stress = analysis["loss_before_first_refusal"]
    check(stress is not None, "В свидетельстве нужен достижимый общий порог")
    global_bp = Fraction(stress["before_refusal_bp_exclusive"])
    witness_bp = Fraction(stress["attaining_shift_bp"])
    tied = {(row["date"], row["security_id"]) for row in analysis["first_refusal"]["any"]["keys"]}
    results = []
    for row in accepted:
        threshold = Fraction(row["first_refusal_bp"])
        limit_bp = Fraction(row["unrounded_headroom_bp"])
        samples = (("own_last_tick", limit_bp, True), ("above_continuous_limit", (limit_bp + threshold) / 2, True),
                   ("own_first_refusal", threshold, False))
        for name, shift, accepted_at_tick in samples:
            request = deepcopy(requests[row["date"]])
            price = _modified_price(row, shift)
            request["prices_cents"][row["security_id"]] = price
            response = process(request)
            check(response["status"] == "OK", "Отказ лимита должен допускать закрытие")
            fill = _fill(response, row["security_id"])
            check(fill["filled"] == (row["filled"] if accepted_at_tick else 0), "Порог отдельной заявки не подтвердился")
            results.append(_witness(row, name, shift, price, fill))
    loss = 0
    for date, original in requests.items():
        today = [row for row in accepted if row["date"] == date]
        for name, shift in (("common_last_plateau", witness_bp), ("common_first_refusal", global_bp)):
            request = deepcopy(original)
            for row in today:
                request["prices_cents"][row["security_id"]] = _modified_price(row, shift)
            response = process(request)
            check(response["status"] == "OK", "Совместное смещение не дало закрытия")
            for row in today:
                code = row["security_id"]
                price = request["prices_cents"][code]
                fill = _fill(response, code)
                failed = name == "common_first_refusal" and (date, code) in tied
                check(fill["filled"] == (0 if failed else row["filled"]), "Набор первых отказов не подтвердился")
                if name == "common_last_plateau":
                    loss += (price - row["close_cents"]) * row["filled"] * CENT + fill["fee_micro"] - row["fee_micro"]
                results.append(_witness(row, name, shift, price, fill))
    check(loss == stress["total_loss_micro"], "Учтенные затраты не совпали на последней ступени")
    return results


def _witness(row, name, shift, price, fill):
    return {"year": row["year"], "signal": row["signal"], "date": row["date"], "security_id": row["security_id"],
            "side": row["side"], "required_exit": row["required_exit"], "probe": name, "input_shift_bp": str(shift),
            "reference_close_cents": row["close_cents"], "limit_cents": row["limit_cents"], "shifted_price_cents": price,
            "filled": fill["filled"], "fee_micro": fill["fee_micro"]}
