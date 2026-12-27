"""Искусственные закрытые счета для контроля формулы и пакетов"""

from copy import deepcopy
from typing import Any


MICRO = 1_000_000
CENT_MICRO = 10_000
ACTIVE = tuple(f"S{index:02d}" for index in range(1, 17))
UNIFORM = dict.fromkeys(ACTIVE, 10_000)
ENTRY = "2019-12-31"
LATER = "2020-02-28"


def request(model, cash, *, signal=LATER, prices=None, stock=None, pending=0, rights=0) -> dict[str, Any]:
    marks = dict(UNIFORM if prices is None else prices)
    held = dict(stock or {})
    own_marks = {sid: marks[sid] for sid in held}
    pending_rows = [dict(security_id="OLD", origin="2020-02-14", release=None, amount_micro=pending)] if pending else []
    right_rows = [dict(security_id="OLD", origin="2020-02-14", planned="2020-03-16", amount_micro=rights)] if rights else []
    equity = sum(held[sid] * own_marks[sid] * CENT_MICRO for sid in held)
    account = dict(model=model, date=signal, cash_micro=cash, unsettled=pending_rows, rights=right_rows,
                   stock=held, marks_cents=own_marks, nav_micro=cash + pending + rights + equity)
    return dict(model=model, signal=signal, active=list(ACTIVE), marks_cents=marks, account=account)


def synthetic_cases():
    initial_e = request("E", 100_000 * MICRO, signal=ENTRY)
    exact_lot_capital = 100_024 * MICRO
    touches = request("E", 68_516_650_000, prices={**UNIFORM, "EXIT": 10_000},
                      stock={**dict.fromkeys(ACTIVE[:4], 50), "S05": 70, "S06": 30, "EXIT": 15})
    varied = dict(zip(ACTIVE, (10_003, 23_417, 6_399, 17_429, 1_000, 14_762, 985, 5_874, 19_269,
                              22_517, 3_812, 14_645, 23_799, 3_333, 7_095, 9_871), strict=True)) | {"EXIT": 15_003}
    nonliquid: dict[str, Any] = dict(prices=varied, stock={"S01": 90, "S02": 3, "S03": 55, "S04": 1, "EXIT": 90},
                                    pending=42_000 * MICRO, rights=2_900 * MICRO)
    missing = deepcopy(initial_e)
    del missing["marks_cents"]["S16"]
    inconsistent = deepcopy(touches)
    inconsistent["account"]["nav_micro"] += 1
    return {
        "initial_e": initial_e,
        "lot_below": request("E", exact_lot_capital - 1),
        "lot_exact": request("E", exact_lot_capital),
        "lot_above": request("E", exact_lot_capital + 1),
        "four_touches": touches,
        "scarce_cash": request("E", 4_700 * MICRO, **nonliquid),
        "zero_cash": request("E", 0, **nonliquid),
        "initial_c": request("C", 100_000 * MICRO, signal=ENTRY),
        "liquidate_c": request("C", 0, **nonliquid),
        "missing_mark": missing,
        "bad_nav": inconsistent,
    }
