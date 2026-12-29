"""Две фазы учебного счета, суммы в миллионных USD."""

import json
import re
from typing import NoReturn


CENT = 10_000
FEE_PER_CENT = 3
ISSUES = ("A", "B")
STATE_FIELDS = ("as_of", "cash", "old", "marks", "claims")
TICKET_FIELDS = ("month", "model", "old", "marks", "nav_before", "opening", "pending", "target", "package")
PACKAGE_FIELDS = ("submitted", "limits", "reserve")
SETTLEMENT_FIELDS = ("filled", "paid", "sale", "fee")


def _reject(key, status="STOP") -> NoReturn:
    raise ValueError(f"{status} {key}")


def _mapping(value, key) -> dict:
    if value is None:
        _reject(key, "UNKNOWN")
    if not isinstance(value, dict):
        _reject(key)
    return value


def _fields(value, names, key) -> dict:
    value = _mapping(value, key)
    for name in names:
        if name not in value:
            _reject(f"{key}/{name}", "UNKNOWN")
    if value.keys() != set(names):
        _reject(key)
    return value


def _integer(value, key, *, minimum: int | None = 0):
    if value is None:
        _reject(key, "UNKNOWN")
    if type(value) is not int or (minimum is not None and value < minimum):
        _reject(key)
    return value


def _vector(value, key, *, minimum: int | None = 0, optional=False):
    if value is None:
        _reject(key, "UNKNOWN")
    if not isinstance(value, tuple) or len(value) != 2:
        _reject(key)
    for issue, item in zip(ISSUES, value):
        if item is not None or not optional:
            _integer(item, f"{key}/{issue}", minimum=minimum)
    return value


def _month(value, key):
    if value is None:
        _reject(key, "UNKNOWN")
    if (not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value)
            or value.startswith("0000")):
        _reject(key)
    return int(value[:4]) * 12 + int(value[5:])


def _claims(value, key, latest):
    value = _mapping(value, key)
    for claim, amount in value.items():
        if not isinstance(claim, str) or claim[7:] not in ("/S", "/A", "/B"):
            _reject(f"{key}/{claim}")
        if _month(claim[:7], f"{key}/{claim}") > latest:
            _reject(f"{key}/{claim}")
        _integer(amount, f"{key}/{claim}", minimum=1)
    return value


def _check_state(state):
    _fields(state, STATE_FIELDS, "state")
    as_of = _month(state["as_of"], "state/as_of")
    _integer(state["cash"], "state/cash")
    _vector(state["old"], "state/old")
    _vector(state["marks"], "state/marks", minimum=1, optional=True)
    _claims(state["claims"], "state/claims", as_of)
    return as_of


def save_state(state):
    """Вернуть снимок JSON, включая неизвестные отметки и непогашенные права."""
    _check_state(state)
    return json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        _reject("checkpoint/duplicate")
    return result


def load_state(text):
    """Восстановить кортежи, кассу и требования из снимка."""
    if text is None:
        _reject("checkpoint", "UNKNOWN")
    try:
        state = json.loads(text, object_pairs_hook=_json_object)
    except (ValueError, TypeError) as error:
        if isinstance(error, ValueError) and str(error).startswith("STOP "):
            raise
        _reject("checkpoint")
    _fields(state, STATE_FIELDS, "state")
    for field in ("old", "marks"):
        if isinstance(state[field], list):
            state[field] = tuple(state[field])
    _check_state(state)
    return state


def _model_code(model):
    if model is None:
        _reject("model", "UNKNOWN")
    if model in ("H", "M"):
        return "h"
    if model == "B":
        return "b"
    _reject("model")


def _invoke(function, key, *args):
    if function is None:
        _reject(key, "UNKNOWN")
    if not callable(function):
        _reject(key)
    return function(*args)


def _incoming(state, confirmed, release, as_of):
    if confirmed is None:
        _reject("confirmed", "UNKNOWN")
    if not isinstance(confirmed, tuple):
        _reject("confirmed")
    deductions = set()
    for claim in confirmed:
        if claim is None:
            _reject("confirmed/key", "UNKNOWN")
        if not isinstance(claim, str) or claim in deductions or claim not in state["claims"]:
            _reject(f"confirmed/{claim}")
        deductions.add(claim)
    result = _invoke(release, "release", state["cash"], dict(state["claims"]), confirmed)
    if result is None:
        _reject("release", "UNKNOWN")
    if not isinstance(result, tuple) or len(result) != 2:
        _reject("release")
    opening = _integer(result[0], "release/opening")
    pending = _claims(result[1], "release/pending", as_of)
    expected_opening = state["cash"] + sum(state["claims"][claim] for claim in confirmed)
    expected_pending = state["claims"].keys() - deductions
    if opening != expected_opening:
        _reject("release/opening")
    if pending.keys() != expected_pending or any(pending[claim] != state["claims"][claim] for claim in pending):
        _reject("release/pending")
    return opening, dict(pending)


def _valuation(cash, claims, quantities, marks):
    stock_value = CENT * sum(quantity * mark for quantity, mark in zip(quantities, marks) if quantity)
    return cash + sum(claims.values()) + stock_value


def _package(package, old, target, opening, marks):
    _fields(package, PACKAGE_FIELDS, "package")
    submitted = _vector(package["submitted"], "package/submitted", minimum=None)
    limits = _vector(package["limits"], "package/limits")
    reserve = _integer(package["reserve"], "package/reserve")
    expected_reserve = 0
    for issue, held, wanted, order, mark, limit in zip(ISSUES, old, target, submitted, marks, limits):
        change = wanted - held
        if not min(change, 0) <= order <= change:
            _reject(f"package/submitted/{issue}")
        if order > 0:
            expected_limit = mark + mark // 1_000
            expected_reserve += order * limit * (CENT + FEE_PER_CENT)
        elif order < 0:
            expected_limit = mark - mark // 1_000
        else:
            expected_limit = 0
        if limit != expected_limit:
            _reject(f"package/limits/{issue}")
    if reserve != expected_reserve or reserve > opening:
        _reject("package/reserve")
    return dict(package)


def plan(state, signal, model, confirmed, target, release, prepare):
    """Зафиксировать заявку до появления сообщения об исполнении."""
    as_of = _check_state(state)
    _mapping(signal, "signal")
    month = signal.get("month")
    if _month(month, "signal/month") != as_of + 1:
        _reject("signal/month")
    marks = _vector((signal.get("mark_a"), signal.get("mark_b")), "signal/marks", minimum=1)
    if marks != _vector(state["marks"], "state/marks", minimum=1):
        _reject("signal/marks")
    field = _model_code(model)
    codes = signal.get(field)
    if codes is None:
        _reject(f"signal/{field}", "UNKNOWN")
    if not isinstance(codes, str) or not re.fullmatch(r"[UDN]{2}", codes):
        _reject(f"signal/{field}")

    opening, pending = _incoming(state, confirmed, release, as_of)
    old = state["old"]
    nav_before = _integer(_valuation(opening, pending, old, marks), "nav_before", minimum=1)
    wanted = _vector(_invoke(target, "target", nav_before, old, codes, marks), "target")
    proposed = _invoke(prepare, "prepare", old, wanted, opening, marks)
    package = _package(proposed, old, wanted, opening, marks)
    return dict(month=month, model=model, old=old, marks=marks, nav_before=nav_before,
                opening=opening, pending=pending, target=wanted, package=package)


def _check_ticket(ticket):
    _fields(ticket, TICKET_FIELDS, "ticket")
    month = _month(ticket["month"], "ticket/month")
    _model_code(ticket["model"])
    old = _vector(ticket["old"], "ticket/old")
    marks = _vector(ticket["marks"], "ticket/marks", minimum=1)
    pending = _claims(ticket["pending"], "ticket/pending", month - 1)
    opening = _integer(ticket["opening"], "ticket/opening")
    wanted = _vector(ticket["target"], "ticket/target")
    nav = _integer(ticket["nav_before"], "ticket/nav_before", minimum=1)
    if nav != _valuation(opening, pending, old, marks):
        _reject("ticket/nav_before")
    return _package(ticket["package"], old, wanted, opening, marks)


def _settlement(later, package, settle):
    prices = _vector((later.get("price_a"), later.get("price_b")), "later/price", minimum=1, optional=True)
    for issue, price, order in zip(ISSUES, prices, package["submitted"]):
        if price is None and order:
            _reject(f"later/price/{issue}", "UNKNOWN")
    response = _invoke(settle, "settle", dict(package), prices)
    result = _fields(response, SETTLEMENT_FIELDS, "settle")
    filled = _vector(result["filled"], "settle/filled", minimum=None)
    for issue, fill, order, limit, price in zip(ISSUES, filled, package["submitted"], package["limits"], prices):
        eligible = (order > 0 and price <= limit) or (order < 0 and price >= limit)
        if fill != (order if eligible else 0):
            _reject(f"settle/filled/{issue}")

    signed = [quantity * price for quantity, price in zip(filled, prices) if quantity]
    expected = {
        "paid": sum(amount * (CENT + FEE_PER_CENT) for amount in signed if amount > 0),
        "sale": -sum(amount * (CENT - FEE_PER_CENT) for amount in signed if amount < 0),
        "fee": sum(abs(amount) for amount in signed) * FEE_PER_CENT,
    }
    for field, amount in expected.items():
        if _integer(result[field], f"settle/{field}") != amount:
            _reject(f"settle/{field}")
    if result["paid"] > package["reserve"]:
        _reject("settle/paid")
    return prices, result


def _new_claims(month, old, units, sale, pending, accrue):
    proposed = _invoke(accrue, "accrue", month, old, units, sale)
    new = _claims(proposed, "accrue", _month(month, "ticket/month"))
    for claim in sorted(new.keys() & pending.keys()):
        _reject(f"accrue/{claim}")
    earned = tuple(quantity * unit for quantity, unit in zip(old, units))
    expected = {f"{month}/{kind}": amount for kind, amount in zip(("S", *ISSUES), (sale, *earned)) if amount}
    if new != expected:
        _reject("accrue/claims")
    return {**pending, **new}, sum(earned)


def post(ticket, later, settle, accrue):
    """Отразить известные исполнения и отдельно определить оценку закрытия."""
    package = _check_ticket(ticket)
    _mapping(later, "later")
    month = later.get("month")
    _month(month, "later/month")
    if month != ticket["month"]:
        _reject("later/month")
    prices, settled = _settlement(later, package, settle)
    units = _vector((later.get("unit_a"), later.get("unit_b")), "later/unit")
    closes = _vector((later.get("close_a"), later.get("close_b")), "later/close", minimum=1, optional=True)
    old, marks = ticket["old"], ticket["marks"]
    filled, paid, sale, fee = (settled[field] for field in SETTLEMENT_FIELDS)
    claims, earned = _new_claims(month, old, units, sale, ticket["pending"], accrue)
    ending = tuple(quantity + fill for quantity, fill in zip(old, filled))
    cash = ticket["opening"] - paid
    slippage = CENT * sum(fill * (price - mark) for fill, price, mark in zip(filled, prices, marks) if fill)
    state = dict(as_of=month, cash=cash, old=ending, marks=closes, claims=claims)
    status, revaluation, nav_after = "UNKNOWN", None, None
    if all(mark is not None or quantity == 0 for quantity, mark in zip(ending, closes)):
        revaluation = CENT * sum(quantity * (close - start)
                                 for quantity, close, start in zip(ending, closes, marks) if quantity)
        nav_after = _valuation(cash, claims, ending, closes)
        if nav_after != ticket["nav_before"] + revaluation - slippage - fee + earned:
            _reject("nav_after")
        status = "OK"
    detail = dict(status=status, filled=filled, paid=paid, sale=sale, fee=fee, earned=earned,
                  slippage=slippage, revaluation=revaluation, nav_after=nav_after)
    return state, detail
