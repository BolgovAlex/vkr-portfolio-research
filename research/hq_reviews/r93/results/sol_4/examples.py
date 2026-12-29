"""Изолированные одношаговые пробы на новых датированных ценах R93"""

import csv
import json

from analysis import _r92, compare_pair
from r93_sol4_execution import CENT, FEE_BP, YEARS

_close = _r92.hq_module("r93_sol4_example_close", "r83/results/sol_4/adapter.py").process
INITIAL = 100_000 * 1_000_000


def _path(year, model, signal, day, calendar, code, mark, observation, quantity):
    initial = {
        "model": model, "date": signal, "nav_micro": INITIAL, "cash_micro": INITIAL,
        "stock": {}, "marks_cents": {}, "rights": [], "unsettled": [],
    }
    limit = mark + mark // 20
    orders = [{"security_id": code, "held": 0, "change": quantity, "limit_cents": limit,
               "required_exit": False}] if quantity else []
    prices = {code: observation["prices_cents"][code]} if quantity else {}
    close = _close({"op": "close", "synthetic": True, "year": year, "model": model, "signal": signal, "date": day,
                    "account": initial, "calendar": calendar, "orders": orders, "prices_cents": prices})
    if close["status"] != "OK":
        raise ValueError(f"Изолированный Close недоступен: {year}, {model}")
    done = close["fills"][0]["filled"] if quantity else 0
    fee = close["fills"][0]["fee_micro"] if quantity else 0
    if done != quantity:
        raise ValueError(f"Изолированная заявка вышла за лимит: {year}, {model}")
    account = dict(initial, date=day, cash_micro=INITIAL - done * prices.get(code, 0) * CENT - fee,
                   stock={code: done} if done else {}, marks_cents=prices, nav_micro=INITIAL - fee)
    return {
        "year": year, "model": model, "calendar": calendar, "initial": initial,
        "status": "OK", "issues": [], "prefix": True, "available_through": day,
        "days": [{
            "date": day, "signal": signal, "observation": observation,
            "decision": {"status": "OK", "fixture": "ISOLATED_FIXED_QUANTITY"},
            "orders": orders, "reserve_micro": quantity * limit * (CENT + FEE_BP),
            "actions": {"status": "OK", "earned": [], "paid": [], "rights": [], "earned_micro": 0, "paid_micro": 0},
            "close": close, "day": {"status": "OK", "account": account, "fees_micro": fee,
                                    "released_micro": 0, "failed_exits": []},
        }],
    }


def fixtures(root):
    hq = root / "research/hq_reviews"
    with (hq / "r82/shared/calendar.csv").open(newline="", encoding="utf-8") as file:
        dates = list(csv.DictReader(file))
    for year in YEARS:
        case = json.loads((hq / f"r93/shared/control_{year}.json").read_bytes())
        if case["label"] != "SYNTHETIC" or case["year"] != year:
            raise ValueError(f"Недоступен назначенный учебный срез: {year}")
        calendar = [row for row in dates if row["year"] == year]
        signal = calendar[0]["date"]
        month = case["signals"][signal]
        code, day = month["active"][15], month["next_session"]
        observation = case["sessions"][day]
        mark = month["marks_cents"][code]
        yield year, {
            "H": _path(year, "H", signal, day, calendar, code, mark, observation, 250),
            "M": _path(year, "M", signal, day, calendar, code, mark, observation, 100),
            "B": _path(year, "B", signal, day, calendar, code, mark, observation, 0),
        }


def isolated_results(root):
    for year, paths in fixtures(root):
        h, m, b = (paths[name] for name in ("H", "M", "B"))
        yield {"year": year, "case": "SAME_PRICE_DIFFERENT_SIZE", "result": compare_pair(h, m)}
        yield {"year": year, "case": "ZERO_RELATIVE_DENOMINATOR", "result": compare_pair(h, b)}
        l0 = dict(h, days=[], available_through=h["initial"]["date"])
        r0 = dict(m, days=[], available_through=m["initial"]["date"])
        yield {"year": year, "case": "NO_COMMON_TRANSITION", "result": compare_pair(l0, r0)}
        yield {"year": year, "case": "DIFFERENT_BOUNDARY", "result": compare_pair(h, r0)}
