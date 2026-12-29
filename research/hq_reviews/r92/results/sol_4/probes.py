"""Однозаявочные пробы R83 на датированных искусственных входах R92"""

import csv
import json
from pathlib import Path

from r92_sol4_limits import CODES, CENT_MICRO, DIRECTIONS, FEE_BP, band_limit, hq_module, nominal_fields, price_fields, signal_mark

_calendar = hq_module("r92_sol4_r82_calendar", "r82/results/sol_4/adapter.py")
_close = hq_module("r92_sol4_r83_close", "r83/results/sol_4/adapter.py").process
_account = hq_module("r92_sol4_hq_probe", "r92/probe.py").isolated_account
YEARS = ("2019", "2021")
MODEL = "H"
START_MICRO = 100_000 * 1_000_000


def inputs(root):
    hq = root / "research/hq_reviews"
    with (hq / "r82/shared/calendar.csv").open(newline="", encoding="utf-8") as file:
        calendar = list(csv.DictReader(file))
    with (hq / "r82/shared/schedule.csv").open(newline="", encoding="utf-8") as file:
        schedule = list(csv.DictReader(file))
    for year in YEARS:
        path = hq / f"r92/shared/control_{year}.json"
        case = json.loads(path.read_bytes())
        dates = [row for row in calendar if row["year"] == year]
        windows = [row for row in schedule if row["year"] == year]
        scope = _calendar.calendar_index(year, dates)
        if case["label"] != "SYNTHETIC" or case["year"] != year or len(windows) != 12 or (
            [r["signal"] for r in windows] != list(scope["signals"])
            or case["signals"].keys() != set(scope["signals"])
        ):
            raise ValueError(f"Нет закрепленной сетки R92: {year}")
        yield case, dates, windows, scope


def _check_signal(case, schedule, scope):
    signal = schedule["signal"]
    month = case["signals"][signal]
    index = scope["trading"].index(signal)
    date = month["next_session"]
    if date != schedule["next_session"] or date != scope["trading"][index + 1] or month["end"] != schedule["end"]:
        raise ValueError(f"Срок R92 расходится с R82: {signal}")
    session = case["sessions"][date]
    if session["signal"] != signal:
        raise ValueError(f"Неверный сигнал у закрытия: {date}")
    active, marks = month["active"], month["marks_cents"]
    if len(active) != 16 or len(set(active)) != 16 or not set(active) <= CODES:
        raise ValueError(f"Непригодный активный состав: {signal}")
    known = 0
    for code, mark in sorted(marks.items()):
        if mark is not None and mark != "UNKNOWN":
            if type(mark) is not int or mark != signal_mark(code, index):
                raise ValueError(f"Нарушена формула сигнальной отметки: {signal}, {code}")
            known += 1
    prior = case["sessions"].get(signal)
    prior_prices = prior["prices_cents"] if prior else {}
    common = set(marks) & set(prior_prices)
    overlap = sum(type(marks[k]) is int and type(prior_prices[k]) is int for k in common)
    if any(type(marks[k]) is int and type(prior_prices[k]) is int and marks[k] != prior_prices[k] for k in common):
        raise ValueError(f"Разные цены на общей дате: {signal}")
    return month, session, known, overlap


def _sell_account(account, code, mark, size):
    stock = dict(account["stock"])
    stock[code] = max(stock.get(code, 0), size)
    marks = dict(account["marks_cents"], **{code: mark})
    equity = sum(stock[s] * p * CENT_MICRO for s, p in marks.items())
    return dict(account, stock=stock, marks_cents=marks, cash_micro=START_MICRO - equity)


def close_request(account, year, signal, date, calendar, orders, prices):
    needed = account["stock"].keys() | {order["security_id"] for order in orders}
    return {
        "op": "close", "synthetic": True, "year": year, "model": MODEL, "signal": signal, "date": date,
        "calendar": calendar, "account": account, "orders": orders,
        "prices_cents": {s: prices[s] for s in sorted(needed & prices.keys())},
    }


def _expected(order, selected, scope, date):
    if selected is None or selected == "UNKNOWN":
        return None
    if type(selected) is not int or selected <= 0:
        raise ValueError("Цена пробы должна быть положительным целым центом")
    quantity = order["change"]
    direction = 1 if quantity > 0 else -1
    fill = quantity if direction * (order["limit_cents"] - selected) >= 0 else 0
    release = _calendar.sale_timeline(scope, date)["release"] if fill < 0 else None
    return {
        "security_id": order["security_id"], "change": quantity, "filled": fill, "price_cents": selected,
        "fee_micro": FEE_BP * abs(fill) * selected, "required_exit": order["required_exit"], "release": release,
    }


def probe_case(account, calendar, scope, date, code, side, mark, observed, variant, required_exit=False):
    quantity = account["stock"][code] if required_exit else 100
    order = {"security_id": code, "held": account["stock"].get(code, 0), "change": quantity * DIRECTIONS[side],
             "limit_cents": band_limit(mark, side), "required_exit": required_exit}
    prices = dict(observed)
    if variant == "TOUCH":
        prices[code] = order["limit_cents"]
    elif variant == "FIRST_REJECT":
        prices[code] = order["limit_cents"] + DIRECTIONS[side]
    elif variant == "MISSING_CLOSE":
        prices.pop(code, None)
    request = close_request(account, scope["year"], account["date"], date, calendar, [order], prices)
    reply = _close(request)
    anchor_sale = side == "sell" and account["date"] == scope["first_day"]
    key, reason = "", ""
    if reply["status"] != "OK":
        issue = reply["issues"][0]
        key, reason = issue["key"], issue["reason"]
    selected = prices.get(code)
    if selected == "UNKNOWN":
        selected = None
    if anchor_sale and (reply["status"] != "STOP" or reason != "INVALID_INITIAL_ACCOUNT"):
        raise ValueError("R83 снял запрет начальной продажи на пустом счете")
    expected = _expected(order, selected, scope, date) if reply["status"] == "OK" or anchor_sale else None
    if reply["status"] == "OK" and reply["fills"] != [expected]:
        raise ValueError(f"Ответ закрытия расходится с независимой проверкой: {date}, {code}")
    filled = expected["filled"] if expected is not None else None
    fee = expected["fee_micro"] if expected is not None else None
    observed_status = "FILLED" if filled else "LIMIT_REJECT" if filled == 0 else reply["status"]
    blocking = bool(required_exit and filled == 0) if filled is not None else None
    future_signal = None
    if blocking:
        future_signal = next((s for s in scope["signals"] if s >= date), "OUTSIDE")
    row = {
        "year": scope["year"], "signal": account["date"], "date": date, "security_id": code,
        "side": side, "required_exit": required_exit, "variant": variant,
        "scope": "LIMIT_ONLY_INITIAL_SALE" if anchor_sale else "R83_CLOSE",
        "held": order["held"], "order_change": order["change"],
        "limit_cents": order["limit_cents"], "close_cents": selected, "filled": filled,
        "gross_micro": abs(filled) * selected * CENT_MICRO if filled is not None and selected is not None else None,
        "fee_micro": fee, "release": expected["release"] if expected is not None else None,
        "settlement_date": _calendar.sale_timeline(scope, date)["settlement_date"]
        if filled is not None and filled < 0 else None,
        "confirmed_model_fill": reply["status"] == "OK" and bool(filled),
        "status": observed_status, "adapter_status": reply["status"], "issue_key": key, "issue_reason": reason,
        "remaining_shares": order["held"] + filled if filled is not None else None,
        "blocks_next_decision": blocking, "next_blocked_signal": future_signal,
        "next_decision_reason": "REQUIRED_EXIT_LIMIT_REJECT" if blocking else None,
        "next_decision_status": ("OUTSIDE" if future_signal == "OUTSIDE" else "STOP")
        if blocking else "UNKNOWN" if blocking is None else "NOT_BLOCKED_BY_ORDER",
        "reserve_micro": order["change"] * order["limit_cents"] * (CENT_MICRO + FEE_BP) if side == "buy" else 0,
    }
    row.update(price_fields(mark, selected, order["limit_cents"], side))
    row.update(nominal_fields(row))
    return row, request, reply


def _unknown_mark(year, signal, date, code, side, required, size):
    return {
        "year": year, "signal": signal, "date": date, "security_id": code, "side": side,
        "required_exit": required, "variant": "BASELINE", "scope": "MARK_CHECK",
        "order_change": size * DIRECTIONS[side], "status": "UNKNOWN",
        "adapter_status": "NOT_CALLED", "issue_key": f"marks_cents/{code}", "issue_reason": "SIGNAL_MARK_MISSING",
        "blocks_next_decision": None,
    }


def collect(root: Path):
    rows, audit, sample_paths = [], [], []
    for case, calendar, windows, scope in inputs(root):
        previous = []
        year = case["year"]
        for schedule in windows:
            signal = schedule["signal"]
            month, session, known, overlap = _check_signal(case, schedule, scope)
            date, active = month["next_session"], month["active"]
            marks, observed = month["marks_cents"], session["prices_cents"]
            audit.append({"year": year, "signal": signal, "date": date, "active": len(active),
                          "known_signal_marks": known, "matches_on_prior_close_intersection": overlap})
            if any(type(marks.get(code)) is not int for code in previous):
                # Состояние из probe.py использует все прежние позиции
                blocked = sorted(code for code in previous if type(marks.get(code)) is not int)
                for code in blocked:
                    rows.append(_unknown_mark(year, signal, date, code, "sell", code not in active, 40 + 7 * int(code[-7:])))
                previous = list(active)
                continue
            account = _account(MODEL, signal, previous, marks)
            for code in sorted(active):
                if type(marks.get(code)) is not int:
                    rows.extend(_unknown_mark(year, signal, date, code, side, False, 100) for side in DIRECTIONS)
                    continue
                mark = marks[code]
                for side in DIRECTIONS:
                    own = _sell_account(account, code, mark, 100) if side == "sell" else account
                    for variant in ("BASELINE", "TOUCH", "FIRST_REJECT"):
                        row, request, reply = probe_case(own, calendar, scope, date, code, side, mark, observed, variant)
                        rows.append(row)
                        if signal == scope["first_day"] and code == sorted(active)[0] and side == "buy" and variant == "BASELINE":
                            sample_paths.extend(_single_step_paths(request, reply, case, scope))
            for code in sorted(set(previous) - set(active)):
                for variant in ("BASELINE", "TOUCH", "FIRST_REJECT", "MISSING_CLOSE"):
                    row, _, _ = probe_case(account, calendar, scope, date, code, "sell", marks[code], observed, variant, True)
                    rows.append(row)
            previous = list(active)
    return rows, audit, sample_paths


def _single_step_paths(request, reply, case, scope):
    """Один принятый close и отдельные отказы у следующей отметки"""

    order = request["orders"][0]
    fill = reply["fills"][0]
    security, quantity, close = fill["security_id"], fill["filled"], fill["price_cents"]
    assert reply["status"] == "OK" and quantity > 0
    cash = START_MICRO - quantity * close * CENT_MICRO - fill["fee_micro"]
    day = request["date"]
    account = {
        "model": MODEL, "date": day, "stock": {security: quantity}, "marks_cents": {security: close},
        "cash_micro": cash, "nav_micro": START_MICRO - fill["fee_micro"], "rights": [], "unsettled": [],
    }
    initial, calendar, year = request["account"], request["calendar"], request["year"]
    path = {
        "year": year, "model": MODEL, "calendar": calendar, "initial": initial,
        "status": "OK", "issues": [], "prefix": True,
        "days": [{
            "date": day, "signal": request["signal"], "observation": case["sessions"][day],
            "decision": {"status": "OK", "fixture": "ISOLATED_PROBE"},
            "orders": [order], "reserve_micro": order["change"] * order["limit_cents"] * (CENT_MICRO + FEE_BP),
            "actions": {"status": "OK", "earned": [], "paid": [], "rights": [], "earned_micro": 0, "paid_micro": 0},
            "close": reply, "day": {"status": "OK", "account": account, "fees_micro": fill["fee_micro"],
                                    "released_micro": 0, "failed_exits": []},
        }],
    }
    results = [path]
    next_day = scope["trading"][2]
    for prices in ({}, {security: 0}):
        skipped = _close(close_request(account, year, request["signal"], next_day, calendar, [], prices))
        results.append(path | {"status": skipped["status"], "issues": skipped["issues"],
                               "stop_date": next_day, "stop_op": "close"})
    return results
