"""Сверка подтвержденных закрытий и точные пороги лимитов R84"""

import importlib.util
from collections import Counter
from fractions import Fraction
from pathlib import Path


_HQ = Path(__file__).resolve().parents[3]
_CODES = frozenset(f"CUSIP.ZZ{number:07d}" for number in range(1, 18))
_SIDES = {"buy": 1, "sell": -1}
_BASIS = 10_000


def _calendar_module():
    path = _HQ / "r82/results/sol_4/adapter.py"
    spec = importlib.util.spec_from_file_location("r82_sol4_calendar", path)
    if spec is None or spec.loader is None:
        raise ImportError("Не загружены календарные функции R82")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_calendar = _calendar_module()
_CENT = _calendar.CENT_MICRO
_FEE = _calendar.FEE_BP


class _Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def _expect(condition, key, reason):
    if not condition:
        raise _Issue("STOP", key, reason)


def _field(record, name, key, *, nullable=False):
    _expect(isinstance(record, dict), key, "EXPECTED_OBJECT")
    if name not in record or (not nullable and (record[name] is None or record[name] == "UNKNOWN")):
        raise _Issue("UNKNOWN", f"{key}/{name}", "REQUIRED_FIELD_MISSING")
    return record[name]


def _int(value, key, lower=None):
    _expect(type(value) is int and (lower is None or value >= lower), key, "INVALID_INTEGER")
    return value


def _code(code, key):
    _expect(isinstance(code, str) and code in _CODES, key, "R84_SYNTHETIC_CODE_REQUIRED")
    return code


def _index(rows, key):
    _expect(isinstance(rows, list), key, "EXPECTED_LIST")
    result = {}
    for index, row in enumerate(rows):
        item = f"{key}/{index}"
        code = _code(_field(row, "security_id", item), item)
        _expect(code not in result, f"{key}/{code}", "DUPLICATE_SECURITY")
        result[code] = row
    return result


def _account(account, model, date, key):
    owner = _field(account, "model", key)
    asof = _field(account, "date", key)
    _expect((owner, asof) == (model, date), key, "WRONG_ACCOUNT_OR_DATE")
    stock = _field(account, "stock", key)
    marks = _field(account, "marks_cents", key)
    _expect(isinstance(stock, dict) and isinstance(marks, dict), key, "EXPECTED_STOCK_AND_MARKS")
    _expect(stock.keys() == marks.keys(), key, "MARK_KEYS_MISMATCH")
    for code, shares in stock.items():
        _code(code, f"{key}/stock")
        _int(shares, f"{key}/stock/{code}", 1)
        _int(marks[code], f"{key}/marks_cents/{code}", 1)
    cash = _int(_field(account, "cash_micro", key), f"{key}/cash_micro", 0)
    return stock, marks, cash


def _prepare_day(day, key, stock, price_date, signal):
    _expect(_field(day, "date", key) == price_date and _field(day, "signal", key) == signal,
            key, "BROKEN_DAILY_PREFIX_OR_SIGNAL")
    observation = _field(day, "observation", key)
    _expect(_field(observation, "signal", f"{key}/observation") == signal, key, "OBSERVATION_SIGNAL_MISMATCH")
    ids = _field(observation, "ids", f"{key}/observation")
    _expect(isinstance(ids, list), f"{key}/observation/ids", "EXPECTED_LIST")
    ids_set = {_code(code, f"{key}/observation/ids") for code in ids}
    _expect(len(ids_set) == len(ids), f"{key}/observation/ids", "DUPLICATE_SECURITY")
    raw_prices = _field(observation, "prices_cents", f"{key}/observation")
    orders = _index(_field(day, "orders", key), f"{key}/orders")
    close = _field(day, "close", key)
    _expect(_field(close, "status", f"{key}/close") == "OK", f"{key}/close/status", "UNCONFIRMED_CLOSE_IN_DAYS")
    close_prices = _field(close, "prices_cents", f"{key}/close")
    fills = _index(_field(close, "fills", f"{key}/close"), f"{key}/close/fills")
    _expect(isinstance(raw_prices, dict) and isinstance(close_prices, dict), key, "EXPECTED_PRICE_MAPS")
    needed = stock.keys() | orders.keys()
    _expect(not (raw_prices.keys() - ids_set), f"{key}/observation/prices_cents", "PRICE_OUTSIDE_OBSERVATION")
    _expect(not (close_prices.keys() - needed), f"{key}/close/prices_cents", "EXTRA_CLOSE_PRICE")
    _expect(not (fills.keys() - orders.keys()), f"{key}/close/fills", "FILL_WITHOUT_ORDER")
    for code in sorted(needed):
        value_key = f"{key}/observation/prices_cents/{code}"
        if code not in ids_set:
            raise _Issue("UNKNOWN", value_key, "NEEDED_CODE_OUTSIDE_OBSERVATION")
        price = _int(_field(raw_prices, code, f"{key}/observation/prices_cents"), value_key, 1)
        actual = _int(_field(close_prices, code, f"{key}/close/prices_cents"), f"{key}/close/prices_cents/{code}", 1)
        _expect(actual == price, f"{key}/close/prices_cents/{code}", "CLOSE_PRICE_DIFFERS_FROM_OBSERVATION")
    return orders, fills, close_prices


def _order_row(order, fill, code, price, held, release, context, key):
    order_key = f"{key}/orders/{code}"
    fill_key = f"{key}/close/fills/{code}"
    saved_held = _int(_field(order, "held", order_key), f"{order_key}/held", 0)
    change = _int(_field(order, "change", order_key), f"{order_key}/change")
    limit = _int(_field(order, "limit_cents", order_key), f"{order_key}/limit_cents", 1)
    required_exit = _field(order, "required_exit", order_key)
    _expect(saved_held == held, f"{order_key}/held", "ORDER_HOLDING_MISMATCH")
    _expect(change and held + change >= 0, f"{order_key}/change", "ZERO_ORDER_OR_SELL_ABOVE_HOLDING")
    _expect(type(required_exit) is bool and (not required_exit or change < 0), order_key, "INVALID_REQUIRED_EXIT")
    side = "buy" if change > 0 else "sell"
    direction = _SIDES[side]
    margin = direction * (limit - price)
    executed = change if margin >= 0 else 0
    fee = _FEE * abs(executed) * price
    expected = {"change": change, "filled": executed, "price_cents": price, "fee_micro": fee,
                "required_exit": required_exit, "release": release if executed < 0 else None}
    for name, value in expected.items():
        actual = _field(fill, name, fill_key, nullable=name == "release")
        _expect(type(actual) is type(value) and actual == value, f"{fill_key}/{name}", "FILL_CONTRADICTS_LIMIT_PRICE_OR_FEE")
    failure_price = limit + direction
    feasible = bool(executed and failure_price > 0)
    return {**context, "security_id": code, "side": side, "required_exit": required_exit, "held": held,
            "order_change": change, "filled": executed, "close_cents": price, "limit_cents": limit, "margin_cents": margin,
            "status": "FILLED" if executed else "LIMIT_REJECT", "gross_micro": _CENT * price * abs(executed),
            "fee_micro": fee, "release": expected["release"],
            "already_refused_close_cents": None if executed else price,
            "already_refused_overrun_bp": None if executed else str(Fraction(-margin * _BASIS, price)),
            "refused_notional_at_close_micro": 0 if executed else _CENT * price * abs(change),
            "unrounded_headroom_bp": str(Fraction(margin * _BASIS, price)) if executed else None,
            "first_refused_price_cents": failure_price if feasible else None,
            "first_refusal_bp": str(Fraction((margin + 1) * _BASIS, price)) if feasible else None}


def _totals(rows):
    result = {}
    for side in _SIDES:
        selected = [row for row in rows if row["side"] == side]
        filled = [row for row in selected if row["filled"]]
        refused = [row for row in selected if not row["filled"]]
        result[side] = {"orders": len(selected), "executed": len(filled), "already_refused": len(refused),
                        "executed_shares": sum(abs(row["filled"]) for row in filled),
                        "gross_micro": sum(row["gross_micro"] for row in filled),
                        "fee_micro": sum(row["fee_micro"] for row in filled),
                        "refused_notional_at_close_micro": sum(row["refused_notional_at_close_micro"] for row in refused)}
    return result


def _paid_on_close(account, key):
    if "paid_at_close" not in account:
        return 0
    rows = _field(account, "paid_at_close", key)
    paid_key = f"{key}/paid_at_close"
    _expect(isinstance(rows, list), paid_key, "EXPECTED_LIST")
    total = 0
    for index, row in enumerate(rows):
        item_key = f"{paid_key}/{index}"
        total += _int(_field(row, "amount_micro", item_key), f"{item_key}/amount_micro", 0)
    return total


def _step(day, key, scope, model, position, previous, signal):
    date = scope["trading"][position]
    previous_date = scope["trading"][position - 1]
    incoming_key = f"{key}/incoming_account"
    stock, _, cash = _account(previous, model, previous_date, incoming_key)
    orders, fills, prices = _prepare_day(day, key, stock, date, signal)
    _expect(not orders or signal == previous_date, f"{key}/orders", "ORDERS_OUTSIDE_FIRST_SESSION")
    release = _calendar.sale_timeline(scope, date)["release"] if orders else None
    context = {"year": scope["year"], "model": model, "signal": signal, "date": date}
    rows = []
    for code, order in sorted(orders.items()):
        if code not in fills:
            raise _Issue("UNKNOWN", f"{key}/close/fills/{code}", "ORDER_REPLY_MISSING")
        rows.append(_order_row(order, fills[code], code, prices[code], stock.get(code, 0), release, context, key))
    totals = _totals(rows)
    orders_at_limit = sum((row["limit_cents"] * row["order_change"]) * (_CENT + _FEE) for row in rows if row["side"] == "buy")
    reserve = _int(_field(day, "reserve_micro", key), f"{key}/reserve_micro", 0)
    paid_at_close_micro = decision_cash_micro = None
    if previous_date == signal:
        paid_at_close_micro = _paid_on_close(previous, incoming_key)
        decision_cash_micro = cash - paid_at_close_micro
        _expect(decision_cash_micro >= 0, f"{incoming_key}/paid_at_close", "PAID_AT_CLOSE_EXCEEDS_CASH")
    covered = reserve == 0 if decision_cash_micro is None else orders_at_limit <= reserve <= decision_cash_micro
    _expect(covered and (orders or reserve == 0), f"{key}/reserve_micro", "BUY_RESERVE_NOT_COVERED")
    paid_for_buys = totals["buy"]["gross_micro"] + totals["buy"]["fee_micro"]
    confirmation = _field(day, "day", key)
    confirmation_key = f"{key}/day"
    _expect(_field(confirmation, "status", confirmation_key) == "OK", confirmation_key, "UNCONFIRMED_ACCOUNT_IN_DAYS")
    day_fees = _int(_field(confirmation, "fees_micro", confirmation_key), f"{confirmation_key}/fees_micro", 0)
    _expect(day_fees == sum(side["fee_micro"] for side in totals.values()), confirmation_key, "DAY_FEES_MISMATCH")
    account = _field(confirmation, "account", confirmation_key)
    stock_after, marks_after, _ = _account(account, model, date, f"{confirmation_key}/account")
    expected_stock = Counter(stock)
    for row in rows:
        expected_stock[row["security_id"]] += row["filled"]
    expected_stock = +expected_stock
    _expect(stock_after == dict(expected_stock), confirmation_key, "DAY_STOCK_MISMATCH")
    _expect(marks_after == {code: prices[code] for code in stock_after}, confirmation_key, "DAY_MARK_MISMATCH")
    return rows, {**context, "sides": totals, "fee_micro": day_fees, "prior_cash_micro": cash,
                  "paid_at_close_micro": paid_at_close_micro, "decision_cash_micro": decision_cash_micro,
                  "reserve_micro": reserve, "buys_at_limit_micro": orders_at_limit, "baseline_buy_outlay_micro": paid_for_buys}, account


def _order_key(row):
    return {name: row[name] for name in ("year", "model", "signal", "date", "security_id", "side", "required_exit")}


def _first(rows):
    accepted = [row for row in rows if row["filled"]]
    reachable = [(Fraction(row["first_refusal_bp"]), row) for row in accepted if row["first_refusal_bp"] is not None]
    if not reachable:
        status = "NO_ORDERS" if not rows else "NO_ACCEPTED_ORDERS" if not accepted else "NO_POSITIVE_REFUSAL_PRICE"
        return {"status": status, "bp": None, "keys": []}
    threshold = min(value for value, _ in reachable)
    return {"status": "DEFINED", "bp": str(threshold),
            "keys": [_order_key(row) for value, row in reachable if value == threshold]}


def _stress(rows, daily, threshold, initial_nav):
    """Левый предел реализуется на последней ступени смещения до порога"""
    if threshold is None:
        return None
    boundary = Fraction(threshold)
    records, by_side = [], {side: Counter() for side in _SIDES}
    outlays = Counter()
    plateau = Fraction(0)
    for row in rows:
        if not row["filled"]:
            continue
        size, price = abs(row["filled"]), row["close_cents"]
        exact = price * boundary / _BASIS
        ticks = (exact.numerator - 1) // exact.denominator
        plateau = max(plateau, Fraction(ticks * _BASIS, price))
        direction = _SIDES[row["side"]]
        shifted_price = price + direction * ticks
        gross = size * ticks * _CENT
        fee_delta = size * ticks * _FEE * direction
        parts = {"price_loss_micro": gross, "fee_change_micro": fee_delta, "total_loss_micro": gross + fee_delta}
        by_side[row["side"]].update(parts)
        if row["side"] == "buy":
            outlays[row["date"]] += size * shifted_price * (_CENT + _FEE)
        records.append({**_order_key(row), "filled": row["filled"], "shift_cents": ticks,
                        "shifted_price_cents": shifted_price, **parts})
    reserve = [{"date": row["date"], "reserve_micro": row["reserve_micro"], "buy_outlay_micro": outlays[row["date"]],
                "remaining_reserve_micro": row["reserve_micro"] - outlays[row["date"]]}
               for row in daily if row["reserve_micro"]]
    for parts in by_side.values():
        for name in ("price_loss_micro", "fee_change_micro", "total_loss_micro"):
            parts.setdefault(name, 0)
    total = sum(parts["total_loss_micro"] for parts in by_side.values())
    return {"before_refusal_bp_exclusive": str(boundary), "attaining_shift_bp": str(plateau), "orders": records,
            "sides": {side: dict(parts) for side, parts in by_side.items()}, "total_loss_micro": total,
            "total_loss_bp_of_initial_nav": str(Fraction(total * _BASIS, initial_nav)), "buy_reserve_by_date": reserve}


def summarize(path):
    """Разобрать один принятый путь. Неподтвержденные дни не читаются"""
    confirmed = None
    try:
        year = _field(path, "year", "path")
        model = _field(path, "model", "path")
        status = _field(path, "status", "path", nullable=True)
        _expect(year in ("2019", "2021") and model in _calendar.MODELS, "path", "R84_SYNTHETIC_START_REQUIRED")
        _expect(status in ("OK", "STOP", "UNKNOWN"), "path/status", "INVALID_STATUS")
        calendar = _field(path, "calendar", "path")
        try:
            scope = _calendar.calendar_index(year, calendar)
        except ValueError as error:
            raise _Issue("STOP", "path/calendar", str(error)) from error
        days = _field(path, "days", "path")
        issues = _field(path, "issues", "path")
        _expect(isinstance(days, list) and len(days) < len(scope["trading"]), "path/days", "INVALID_PREFIX_LENGTH")
        _expect(isinstance(issues, list) and bool(issues) == (status != "OK") and
                all(isinstance(item, dict) and all(isinstance(item.get(key), str) and item[key] for key in ("key", "reason"))
                    for item in issues), "path/issues", "ISSUES_DO_NOT_MATCH_PATH_STATUS")
        initial = _field(path, "initial", "path")
        nav = _int(_field(initial, "nav_micro", "path/initial"), "path/initial/nav_micro", 1)
        start = scope["trading"][0]
        stock, _, cash = _account(initial, model, start, "path/initial")
        _expect(cash == nav == _calendar.START_MICRO and not stock, "path/initial", "INVALID_INITIAL_ACCOUNT")
        confirmed = start
        previous, signal = initial, start
        rows, daily = [], []
        for position, day in enumerate(days, 1):
            previous_date = scope["trading"][position - 1]
            if previous_date in scope["signals"]:
                signal = previous_date
            checked, totals, previous = _step(day, f"path/days/{position-1}", scope, model, position, previous, signal)
            rows.extend(checked)
            daily.append(totals)
            confirmed = totals["date"]
        result = {"year": year, "model": model, "status": status, "issues": [dict(issue) for issue in issues],
                  "last_confirmed": confirmed, "transitions": len(daily), "full_calendar": len(daily) == len(scope["trading"]) - 1,
                  "initial_nav_micro": nav, "days": daily, "orders": rows, "gross_micro": sum(row["gross_micro"] for row in rows),
                  "fees_micro": sum(row["fee_micro"] for row in rows)}
        if status != "OK":
            stop_date = _field(path, "stop_date", "path")
            stop_op = _field(path, "stop_op", "path")
            possible_dates = scope["trading"][len(daily):len(daily) + 2]
            _expect(stop_date in possible_dates and isinstance(stop_op, str) and stop_op, "path/stop_date", "STOP_OUTSIDE_PREFIX")
            result.update(stop_date=stop_date, stop_op=stop_op)
        groups = {"any": rows, "buy": [row for row in rows if row["side"] == "buy"],
                  "sell": [row for row in rows if row["side"] == "sell"],
                  "required_exit": [row for row in rows if row["required_exit"]]}
        first = {name: _first(orders) for name, orders in groups.items()}
        has_sale = any(row["filled"] < 0 for row in rows)
        if has_sale and first["any"]["bp"] is not None and Fraction(first["any"]["bp"]) >= _BASIS:
            first["any"] = {"status": "OUTSIDE_POSITIVE_PRICE_DOMAIN", "bp": None, "keys": []}
        return result | {"sides": _totals(rows), "first_refusal": first,
                         "already_refused_keys": [_order_key(row) for row in rows if not row["filled"]],
                         "common_shift_bp_upper_exclusive": str(_BASIS) if has_sale else None,
                         "loss_before_first_refusal": _stress(rows, daily, first["any"]["bp"], nav)}
    except _Issue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": str(error)}], "last_confirmed": confirmed}
