"""Изолированные операции R92 для проверки дневного счета и ошибок переоценки"""

from bisect import bisect_right
from copy import deepcopy
from functools import lru_cache

from driver import CENT_MICRO, START_NAV, Rejected, _load, balance, require, revalue
from isolated import changes, totals


ZZ = "CUSIP.ZZ0000001"
LOT = 1000


@lru_cache(maxsize=1)
def accepted_day(root):
    path = root / "research/hq_reviews/r83/results/sol_2/adapter.py"
    return _load("_r92_sol2_accepted_r83_day", path,
                 "1f27e8154d6421ff2d569f24e5b017433a376f457c202ac5086f9fef6b71ffc7").process


def sale_release(calendar, when):
    settlement = [row["date"] for row in calendar if row["settlement"] == "1"]
    trading = [row["date"] for row in calendar if row["trading"] == "1"]
    due = bisect_right(settlement, when) + 1
    if due >= len(settlement):
        return "OUTSIDE"
    available = bisect_right(trading, settlement[due])
    return trading[available] if available < len(trading) else "OUTSIDE"


def actions_for(rights=()):
    """Для проб начисленные сегодня права оплачиваются этим же закрытием"""
    amount = sum(right["amount_micro"] for right in rights)
    return dict(status="OK", rights=[], earned=list(rights), paid=list(rights),
                earned_micro=amount, paid_micro=amount)


def close_for(calendar, when, orders, prices):
    """Только двойник операции close для изолированных авторских примеров"""
    fills = []
    for order in orders:
        code = order["security_id"]
        change, price = order["change"], prices[code]
        qty = change if (price - order["limit_cents"]) * change <= 0 else 0
        fills.append(dict(security_id=code, change=change, filled=qty, price_cents=price,
                          fee_micro=3 * abs(qty) * price, required_exit=order["required_exit"],
                          release=sale_release(calendar, when) if qty < 0 else None))
    return dict(status="OK", prices_cents=prices, fills=fills)


def reserve_for(orders):
    return sum(max(item["change"], 0) * item["limit_cents"] * (CENT_MICRO + 3) for item in orders)


def fixture(case, calendar, slot, kind):
    signal = sorted(case["signals"])[slot]
    month = case["signals"][signal]
    when = month["next_session"]
    observation = case["sessions"][when]
    old = month["marks_cents"][ZZ]
    close = observation["prices_cents"][ZZ]
    held = 0 if kind == "BUY" else LOT
    change = LOT if kind == "BUY" else -LOT
    limit = close + 1 if kind == "REQUIRED_EXIT_NOT_FILLED" else close
    stock = {ZZ: held} if held else {}
    account = dict(model="H", date=signal, stock=stock, marks_cents={sid: old for sid in stock}, rights=[],
                   unsettled=[], cash_micro=START_NAV - held * old * CENT_MICRO, nav_micro=START_NAV)
    orders = [dict(security_id=ZZ, held=held, change=change, limit_cents=limit, required_exit=change < 0)]
    rights = [dict(security_id=ZZ, origin=when, planned=when, amount_micro=25_000_000)]         if kind == "SELL_WITH_ACCRUAL" else []
    request = dict(op="day", synthetic=True, year=case["year"], model="H", signal=signal, date=when,
                   calendar=calendar, account=account, orders=orders, reserve_micro=reserve_for(orders),
                   actions=actions_for(rights), close=close_for(calendar, when, orders, {ZZ: close}))
    return request, observation, {ZZ: old}


def check_fixture(day, request, observation, dated_marks, kind):
    answer = day(request)
    require(answer["status"] == "OK", kind, str(answer.get("issues")))
    step = {key: request[key] for key in ("date", "orders", "actions", "close")}
    step.update(observation=observation, day=answer)
    audit = revalue(request["account"], step)
    item, = audit["by_security"]
    before, after = request["account"], answer["account"]
    wrong_move = totals(changes(after["stock"], dated_marks, request["close"]["prices_cents"], kind))["price_move_micro"]
    wrong_change = wrong_move + audit["new_rights_micro"] - audit["commission_micro"]
    return dict(case=kind, year=request["year"], date=request["date"], security_id=item["security_id"],
                status=answer["status"], starting_nav_micro=before["nav_micro"],
                previous_cents=dated_marks[ZZ], close_cents=item["close_cents"],
                opening_qty=item["opening_qty"], closing_qty=item["closing_qty"],
                price_move_micro=audit["price_move_micro"], closing_qty_move_micro=wrong_move,
                earned_micro=audit["new_rights_micro"], paid_micro=request["actions"]["paid_micro"],
                commission_micro=audit["commission_micro"], nav_change_micro=audit["nav_change_micro"],
                wrong_change_micro=wrong_change, wrong_minus_actual_micro=wrong_change - audit["nav_change_micro"],
                cash_after_micro=after["cash_micro"], unsettled_after_micro=balance(after, "fixture")["unsettled_micro"],
                failed_exits="|".join(answer["failed_exits"]))


def demonstrations(root, cases, calendars):
    day = accepted_day(root)
    rows = []
    for year, slot, name in (("2019", 0, "BUY"), ("2019", 1, "FULL_SELL"),
                              ("2021", 1, "SELL_WITH_ACCRUAL"), ("2019", 1, "REQUIRED_EXIT_NOT_FILLED")):
        args = fixture(cases[year], calendars[year], slot, name)
        rows.append(check_fixture(day, *args, name))
    request, observation, _ = fixture(cases["2019"], calendars["2019"], 1, "FULL_SELL")
    broken = deepcopy(request)
    del broken["close"]["prices_cents"][ZZ]
    unknown = day(broken)
    require(unknown["status"] == "UNKNOWN", "MISSING_CLOSE", "Пропуск необходимой цены принят")
    valid = day(request)
    disputed = deepcopy(observation)
    disputed["prices_cents"][ZZ] += 1
    step = dict(date=request["date"], orders=request["orders"], close=request["close"], actions=request["actions"],
                day=valid, observation=disputed)
    try:
        revalue(request["account"], step)
    except Rejected as error:
        require(error.status == "STOP", "CLOSE_CONFLICT", "Конфликт источника не остановлен")
        stopped = dict(status=error.status, issues=error.issues)
    else:
        raise AssertionError("Конфликт цены пропущен")
    return rows, {
        "MISSING_CLOSE": unknown, "CLOSE_CONFLICT": stopped,
    }
