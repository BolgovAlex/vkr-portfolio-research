"""Две фазы учебного счета с постоянными ключами выпуска."""

import re
from typing import NoReturn


CENT = 10_000
FEE = 3
BUY = CENT + FEE
SELL = CENT - FEE
ISSUE = re.compile(r"T[0-5][0-9]{2}")
CLAIM = re.compile(r"([0-5][0-9]{2})/([SD])/(T[0-5][0-9]{2})")
STATE_FIELDS = ("step", "cash", "old", "marks", "claims")
SIGNAL_FIELDS = ("step", "active", "h", "b", "marks")
TICKET_FIELDS = ("step", "model", "mode", "old", "marks", "selected",
                 "opening", "pending", "nav_before", "target", "package")
LATER_FIELDS = ("step", "prices", "units", "close")
PACKAGE_FIELDS = ("orders", "reserve")
SETTLE_FIELDS = ("filled", "paid", "sales", "fee")


def _reject(key, status="STOP") -> NoReturn:
    raise ValueError(f"{status} {key}")


def _mapping(value, key, fields=()) -> dict:
    if value is None:
        _reject(key, "UNKNOWN")
    if not isinstance(value, dict):
        _reject(key)
    for field in fields:
        if field not in value:
            _reject(f"{key}/{field}", "UNKNOWN")
    if fields and value.keys() != set(fields):
        _reject(key)
    return value


def _integer(value, key, low: int | None = 0, high: int | None = None) -> int:
    if value is None:
        _reject(key, "UNKNOWN")
    if type(value) is not int or (low is not None and value < low) or (high is not None and value > high):
        _reject(key)
    return value


def _issue(value, key):
    if value is None:
        _reject(key, "UNKNOWN")
    if not isinstance(value, str) or not ISSUE.fullmatch(value):
        _reject(f"{key}/{value}")


def _quantities(value, key, low: int | None = 1):
    values = _mapping(value, key)
    for issue, quantity in values.items():
        _issue(issue, key)
        _integer(quantity, f"{key}/{issue}", low)
    return values


def _prices(value, key, required, *, allow_missing=False, low=1):
    prices = {} if value is None and (allow_missing or not required) else _mapping(value, key)
    result = {}
    for issue in sorted(required):
        price = prices.get(issue)
        result[issue] = None if price is None and allow_missing else _integer(price, f"{key}/{issue}", low)
    return result


def _keys(value, key, size=None):
    if value is None:
        _reject(key, "UNKNOWN")
    if not isinstance(value, tuple) or (size is not None and len(value) != size):
        _reject(key)
    seen = set()
    for issue in value:
        _issue(issue, key)
        if issue in seen:
            _reject(f"{key}/{issue}")
        seen.add(issue)
    return seen


def _choices(model, mode):
    if model is None:
        _reject("model", "UNKNOWN")
    if mode is None:
        _reject("mode", "UNKNOWN")
    if model not in ("H", "B", "M"):
        _reject("model")
    if mode not in ("NEXT", "EVEN"):
        _reject("mode")
    return "b" if model == "B" else "h"


def _claim_info(claim, key, latest):
    match = CLAIM.fullmatch(claim) if isinstance(claim, str) else None
    if match is None or int(match[1]) > latest:
        _reject(f"{key}/{claim}")
    return int(match[1]), match[2], match[3]


def _claims(value, key, latest, *, pending_mode=None):
    values = _mapping(value, key)
    for claim, amount in values.items():
        born, kind, issue = _claim_info(claim, key, latest)
        _integer(amount, f"{key}/{claim}", 1)
        if pending_mode is not None and _due(born, kind, issue, pending_mode) <= latest + 1:
            _reject(f"{key}/{claim}")
    return values


def _due(born, kind, issue, mode):
    delay = 2 if mode == "EVEN" and kind == "D" and int(issue[1:]) % 2 == 0 else 1
    return born + delay


def _check_state(state):
    _mapping(state, "state", STATE_FIELDS)
    step = _integer(state["step"], "state/step", -1, 599)
    _integer(state["cash"], "state/cash")
    old = _quantities(state["old"], "state/old")
    marks = _mapping(state["marks"], "state/marks")
    if marks.keys() - old.keys():
        _reject("state/marks")
    _claims(state["claims"], "state/claims", step)
    return step


def _invoke(function, key, *args):
    if function is None:
        _reject(key, "UNKNOWN")
    if not callable(function):
        _reject(key)
    return function(*args)


def _value(old, marks):
    return {issue: old[issue] * marks[issue] * CENT for issue in old}


def exposure(state):
    """Точная экспозиция и денежный запас до двух пределов."""
    _check_state(state)
    old = state["old"]
    marks = _prices(state["marks"], "state/marks", old)
    values = _value(old, marks)
    stock = sum(values.values())
    biggest = max(values.values(), default=0)
    nav = state["cash"] + sum(state["claims"].values()) + stock
    return dict(nav=nav, stock=stock, max_issue=biggest, slack80=8 * nav - 10 * stock, slack10=nav - 10 * biggest)


def _release(state, step, mode, release):
    cash, claims = state["cash"], state["claims"]
    released = _invoke(release, "release", step, cash, dict(claims), mode)
    if released is None:
        _reject("release", "UNKNOWN")
    if not isinstance(released, tuple) or len(released) != 2:
        _reject("release")
    opening = _integer(released[0], "release/opening")
    pending = _claims(released[1], "release/pending", step - 1, pending_mode=mode)
    for claim in sorted(claims.keys() | pending.keys()):
        if claim not in claims:
            _reject(f"release/pending/{claim}")
        born, kind, issue = _claim_info(claim, "state/claims", step - 1)
        expected = claims[claim] if _due(born, kind, issue, mode) > step else None
        if pending.get(claim) != expected:
            _reject(f"release/pending/{claim}")
    if opening != cash + sum(claims.values()) - sum(pending.values()):
        _reject("release/opening")
    return opening, dict(pending)


def _target(value, selected):
    wanted = _quantities(value, "target", 0)
    for issue in sorted(selected - wanted.keys()):
        _reject(f"target/{issue}", "UNKNOWN")
    for issue in sorted(wanted.keys() - selected):
        _reject(f"target/{issue}")
    return dict(wanted)


def _package(package, old, target, opening, marks):
    _mapping(package, "package", PACKAGE_FIELDS)
    orders = _mapping(package["orders"], "package/orders")
    reserve = _integer(package["reserve"], "package/reserve")
    universe = old.keys() | target.keys()
    for issue in sorted(orders.keys() - universe, key=str):
        _reject(f"package/orders/{issue}")

    remaining = opening
    for issue in sorted(universe):
        change = target.get(issue, 0) - old.get(issue, 0)
        if issue in orders:
            order = orders[issue]
            if order is None:
                _reject(f"package/orders/{issue}", "UNKNOWN")
            if not isinstance(order, tuple) or len(order) != 2:
                _reject(f"package/orders/{issue}")
            quantity = _integer(order[0], f"package/quantity/{issue}", None)
            limit = _integer(order[1], f"package/limit/{issue}", 1)
            if not quantity:
                _reject(f"package/quantity/{issue}")
            mark = marks[issue]
            expected_limit = mark + mark // 1_000 if quantity > 0 else mark - mark // 1_000
            if limit != expected_limit:
                _reject(f"package/limit/{issue}")
        else:
            quantity = 0
        if not min(change, 0) <= quantity <= change:
            _reject(f"package/quantity/{issue}")
        if change > 0:
            mark = marks[issue]
            unit_reserve = BUY * (mark + mark // 1_000)
            remaining -= quantity * unit_reserve
            if remaining < 0:
                _reject(f"package/cash/{issue}")
            if quantity < change and remaining >= unit_reserve:
                _reject(f"package/priority/{issue}")
    if reserve != opening - remaining:
        _reject("package/reserve")
    return dict(orders=dict(orders), reserve=reserve)


def plan(state, signal, model, mode, target, release, prepare):
    """Зафиксировать пакет на сигнале и проверить резерв в порядке ключей."""
    previous = _check_state(state)
    _mapping(signal, "signal", SIGNAL_FIELDS)
    step = _integer(signal["step"], "signal/step", 0, 599)
    if step != previous + 1:
        _reject("signal/step")
    model_field = _choices(model, mode)
    active = _keys(signal["active"], "signal/active")
    selected = signal[model_field]
    selected_keys = _keys(selected, f"signal/{model_field}", 8)
    for issue in sorted(selected_keys - active):
        _reject(f"signal/{model_field}/{issue}")
    old = dict(state["old"])
    previous_marks = _prices(state["marks"], "state/marks", old)
    marks = _mapping(signal["marks"], "signal/marks")
    required_marks = _prices(marks, "signal/marks", old.keys() | selected_keys)
    for issue in sorted(old):
        if previous_marks[issue] != required_marks[issue]:
            _reject(f"signal/marks/{issue}")
    opening, pending = _release(state, step, mode, release)
    nav = _integer(opening + sum(pending.values()) + sum(_value(old, required_marks).values()), "nav_before", 1)
    proposed = _invoke(target, "target", nav, dict(old), dict(marks), selected)
    wanted = _target(proposed, selected_keys)
    package = _package(_invoke(prepare, "prepare", dict(old), dict(wanted), opening, dict(marks)),
                       old, wanted, opening, required_marks)
    return dict(step=step, model=model, mode=mode, old=old, marks=dict(marks), selected=selected,
                opening=opening, pending=pending, nav_before=nav, target=wanted, package=package)


def _check_ticket(ticket):
    _mapping(ticket, "ticket", TICKET_FIELDS)
    step = _integer(ticket["step"], "ticket/step", 0, 599)
    _choices(ticket["model"], ticket["mode"])
    old = _quantities(ticket["old"], "ticket/old")
    selected = _keys(ticket["selected"], "ticket/selected", 8)
    wanted = _target(ticket["target"], selected)
    marks = _prices(ticket["marks"], "ticket/marks", old.keys() | selected)
    opening = _integer(ticket["opening"], "ticket/opening")
    pending = _claims(ticket["pending"], "ticket/pending", step - 1, pending_mode=ticket["mode"])
    nav = _integer(ticket["nav_before"], "ticket/nav_before", 1)
    if nav != opening + sum(pending.values()) + sum(_value(old, marks).values()):
        _reject("ticket/nav_before")
    return _package(ticket["package"], old, wanted, opening, marks)


def _settlement(later, package, settle):
    orders = package["orders"]
    prices = _prices(later["prices"], "later/prices", orders)
    response = _invoke(settle, "settle", dict(orders=dict(orders), reserve=package["reserve"]),
                       dict(later["prices"] or {}))
    result = _mapping(response, "settle", SETTLE_FIELDS)
    filled = _quantities(result["filled"], "settle/filled", None)
    sales = _quantities(result["sales"], "settle/sales")
    paid = _integer(result["paid"], "settle/paid")
    fee = _integer(result["fee"], "settle/fee")
    expected_paid = expected_fee = 0
    expected_sales = {}
    for issue in sorted(orders.keys() | filled.keys()):
        if issue not in orders:
            _reject(f"settle/filled/{issue}")
        quantity, limit = orders[issue]
        price = prices[issue]
        in_limit = (quantity > 0 and price <= limit) or (quantity < 0 and price >= limit)
        executed = filled.get(issue, 0)
        if executed != (quantity if in_limit else 0) or (issue in filled and not executed):
            _reject(f"settle/filled/{issue}")
        if executed > 0:
            expected_paid += executed * price * BUY
        elif executed < 0:
            expected_sales[issue] = -executed * price * SELL
        expected_fee += abs(executed) * price * FEE
    for issue in sorted(sales.keys() | expected_sales.keys()):
        if sales.get(issue) != expected_sales.get(issue):
            _reject(f"settle/sales/{issue}")
    if paid != expected_paid or paid > package["reserve"]:
        _reject("settle/paid")
    if fee != expected_fee:
        _reject("settle/fee")
    return prices, result


def _new_claims(step, old, raw_units, sales, pending, accrue):
    units = _prices(raw_units, "later/units", old, low=0)
    response = _invoke(accrue, "accrue", step, dict(old), dict(raw_units or {}), dict(sales))
    new = _claims(response, "accrue", step)
    expected = {f"{step:03d}/S/{issue}": amount for issue, amount in sales.items()}
    rights = {f"{step:03d}/D/{issue}": old[issue] * unit for issue, unit in units.items() if unit}
    expected.update(rights)
    for claim in sorted(expected.keys() | new.keys()):
        if claim in pending or new.get(claim) != expected.get(claim):
            _reject(f"accrue/{claim}")
    return {**pending, **new}, sum(rights.values())


def post(ticket, later, settle, accrue):
    """Применить известные сделки и оценить сохраненные остатки."""
    package = _check_ticket(ticket)
    _mapping(later, "later", LATER_FIELDS)
    step = _integer(later["step"], "later/step", 0, 599)
    if step != ticket["step"]:
        _reject("later/step")
    prices, settled = _settlement(later, package, settle)
    old, marks = ticket["old"], ticket["marks"]
    filled, paid, sales, fee = (settled[field] for field in SETTLE_FIELDS)
    claims, earned = _new_claims(step, old, later["units"], sales, ticket["pending"], accrue)
    ending = {}
    for issue in sorted(old.keys() | filled.keys()):
        quantity = old.get(issue, 0) + filled.get(issue, 0)
        if quantity:
            ending[issue] = quantity
    close = _prices(later["close"], "later/close", ending, allow_missing=True)
    slippage = CENT * sum(quantity * (prices[issue] - marks[issue]) for issue, quantity in filled.items())
    state = dict(step=step, cash=ticket["opening"] - paid, old=ending, marks=close, claims=claims)
    status, revaluation, nav_after = "UNKNOWN", None, None
    if None not in close.values():
        revaluation = CENT * sum(quantity * (close[issue] - marks[issue]) for issue, quantity in ending.items())
        nav_after = exposure(state)["nav"]
        if nav_after != ticket["nav_before"] + revaluation - slippage - fee + earned:
            _reject("nav_after")
        status = "OK"
    detail = dict(status=status, filled=dict(filled), paid=paid, sales=dict(sales), fee=fee, earned=earned,
                  slippage=slippage, revaluation=revaluation, nav_after=nav_after)
    return state, detail
