"""Одна изолированная проводка и расчет кассовой границы без подачи"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from driver import CENT_MICRO, balance, calendar_grid, load_code, require, revalue


STOCK = "CUSIP.ZZ0000002"
BUY = "CUSIP.ZZ0000003"
FEE = 3


def cash_boundary(desired, limit, cash):
    """Одна положительная заявка, общий множитель и целое округление вниз"""
    unit = limit * (CENT_MICRO + FEE)
    requested = desired * unit
    factor = min(Fraction(1), Fraction(cash, requested))
    financed = int(desired * factor)
    require(financed * unit <= cash, "cash boundary", "Посчитанное количество превысило кассу")
    return dict(desired_shares=desired, limit_cents=limit, unit_reserve_micro=unit,
                full_reserve_micro=requested, buy_cash_factor=str(factor),
                fundable_shares=financed, allocated_reserve_micro=financed * unit,
                full_reserve_gap_micro=cash - requested)


def isolated_cash(root, calendar):
    path = root / Path("research/hq_reviews/r83/results/sol_2/adapter.py")
    day = load_code("_r93_sol2_accepted_r83_day", path,
                    "1f27e8154d6421ff2d569f24e5b017433a376f457c202ac5086f9fef6b71ffc7").process
    _, schedule = calendar_grid(calendar, "2019")
    signal, next_signal = list(schedule)[1:3]
    when = schedule[signal][0]
    old_mark, close = 1000, 999
    initial_cash_m = 20_005_500
    rights = [dict(security_id=STOCK, origin="2019-01-03", planned="OUTSIDE", amount_micro=1_200_000_000)]
    same_nav = initial_cash_m + 11 * old_mark * CENT_MICRO + rights[0]["amount_micro"]
    rows = []
    for model, held in (("H", 10), ("M", 11)):
        buy_qty = 11 - held
        cash = initial_cash_m + buy_qty * old_mark * CENT_MICRO
        account = dict(model=model, date=signal, stock={STOCK: held}, marks_cents={STOCK: old_mark},
                       cash_micro=cash, rights=deepcopy(rights), unsettled=[], nav_micro=same_nav)
        orders, fills = [], []
        reserve = buy_qty * close * (CENT_MICRO + FEE)
        if buy_qty:
            orders.append(dict(security_id=STOCK, held=held, change=buy_qty, limit_cents=close, required_exit=False))
            fills.append(dict(security_id=STOCK, change=buy_qty, filled=buy_qty, price_cents=close,
                              fee_micro=FEE * close * buy_qty, required_exit=False, release=None))
        actions = dict(status="OK", rights=deepcopy(rights), earned=[], paid=[], earned_micro=0, paid_micro=0)
        closing = dict(status="OK", prices_cents={STOCK: close}, fills=fills)
        request = dict(op="day", synthetic=True, year="2019", model=model, signal=signal, date=when,
                       calendar=calendar, account=account, orders=orders, reserve_micro=reserve,
                       actions=actions, close=closing)
        answer = day(request)
        require(answer["status"] == "OK", f"isolated/{model}", str(answer.get("issues")))
        audit = revalue(account, dict(date=when, observation=dict(prices_cents={STOCK: close}),
                                     close=closing, actions=actions, orders=orders, day=answer))
        after = answer["account"]
        free = balance(after, f"isolated/{model}")["free_cash_micro"]
        rows.append(dict(model=model, date=when, common_stock=STOCK, previous_shares=held, closing_shares=after["stock"][STOCK],
                         opening_nav_micro=account["nav_micro"], closing_nav_micro=after["nav_micro"],
                         closing_free_cash_micro=free, opening_mark_cents=old_mark, close_cents=close,
                         revaluation_micro=audit["price_move_micro"], earned_micro=audit["new_rights_micro"],
                         fee_micro=audit["commission_micro"], open_rights_micro=rights[0]["amount_micro"],
                         next_signal=next_signal, candidate=BUY, **cash_boundary(2, 1000, free),
                         next_operation="CALCULATION_ONLY"))
    left, right = rows
    gap = left["closing_nav_micro"] - right["closing_nav_micro"]
    cash_gap = left["closing_free_cash_micro"] - right["closing_free_cash_micro"]
    require(left["closing_shares"] == right["closing_shares"] and gap == cash_gap != 0,
            "isolated/H-M", "Пример не сохраняет денежный разрыв при равных акциях")
    contributions = dict(price_move_diff_micro=left["revaluation_micro"] - right["revaluation_micro"],
                         earned_diff_micro=left["earned_micro"] - right["earned_micro"],
                         negative_fees_diff_micro=right["fee_micro"] - left["fee_micro"])
    require(sum(contributions.values()) == gap, "isolated/H-M", "Разность разложения расходится")
    return rows, dict(status="OK", pair="H-M", date=when, next_signal=next_signal, closing_shares=11,
                      nav_diff_micro=gap, free_cash_diff_micro=cash_gap, **contributions,
                      right_payable_in_window=False, order_sent=False)
