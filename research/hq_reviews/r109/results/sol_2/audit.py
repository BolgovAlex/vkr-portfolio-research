"""Сверка одного уже сохраненного перехода TEST."""

import re
from typing import Literal, NoReturn, overload


CENT = 10_000
FEE = 3
BUY = CENT + FEE
SELL = CENT - FEE
FIRST_CASH = 100_000_000_000
LAST = 599
MODELS = ("H", "B", "M")
BUDGETS = ("0", "1", "2", "ALL")
GATES = ("ADMITTED", "SALE_FAILED", "NO_GUARANTEE")


def fail(key, status="STOP") -> NoReturn:
    raise ValueError(f"{status} {key}")


def same(actual, expected, key):
    if actual != expected:
        fail(key)


@overload
def integer(row, field, location, *, optional: Literal[False] = False, low: int | None = 0) -> int: ...


@overload
def integer(row, field, location, *, optional: Literal[True], low: int | None = 0) -> int | None: ...


def integer(row, field, location, *, optional=False, low: int | None = 0):
    value = row.get(field)
    key = f"{location}/{field}"
    if value in (None, ""):
        if optional:
            return None
        fail(key, "UNKNOWN")
    if type(value) is int:
        number = value
    elif isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value):
        number = int(value)
    else:
        fail(key)
    if low is not None and number < low:
        fail(key)
    return number


def heading(row):
    model, budget = row.get("model"), row.get("budget")
    if model is None or budget is None:
        fail("key", "UNKNOWN")
    if model not in MODELS or budget not in BUDGETS:
        fail(f"{model}/{budget}")
    step = integer(row, "step", f"{model}/{budget}")
    if step > LAST:
        fail(f"{model}/{budget}/{step}")
    return model, budget, step


def location(key):
    return "/".join(map(str, key))


def _known_or_blank(value, known, key):
    if known and value is None:
        fail(key, "UNKNOWN")
    if not known and value is not None:
        fail(key)


def _plan_issue(raw, where, stopped) -> dict:
    issue = raw.get("key")
    if not issue:
        fail(f"{where}/issue", "UNKNOWN")
    if not isinstance(issue, str) or not re.fullmatch(r"T[0-5][0-9]{2}", issue):
        fail(f"{where}/{issue}")
    key = f"{where}/{issue}"
    flags = {field: integer(raw, field, key) for field in ("active", "selected")}
    if any(value not in (0, 1) for value in flags.values()) or flags["selected"] > flags["active"]:
        fail(f"{key}/selected")
    old, target = (integer(raw, field, key) for field in ("old", "target"))
    initial, conditional = (integer(raw, field, key, low=None) for field in ("initial", "conditional"))
    mark = integer(raw, "mark", key, low=1)
    limit = integer(raw, "limit", key, optional=True, low=1)
    required = integer(raw, "required", key, optional=True)
    _known_or_blank(limit, initial != 0, f"{key}/limit")
    _known_or_blank(required, not stopped, f"{key}/required")
    if required not in (None, 0, 1) or (required == 1 and initial >= 0):
        fail(f"{key}/required")
    if not flags["selected"] and (not old or target):
        fail(f"{key}/row_membership")
    change = target - old
    if not min(change, 0) <= initial <= change:
        fail(f"{key}/initial")
    if initial:
        expected_limit = mark + mark // 1_000 if initial > 0 else mark - mark // 1_000
        same(limit, expected_limit, f"{key}/limit")
    if not min(initial, 0) <= conditional <= initial or (stopped and conditional > 0):
        fail(f"{key}/conditional")
    return dict(key=issue, **flags, old=old, mark=mark, target=target, initial=initial,
                conditional=conditional, limit=limit, required=required)


def _reserve(orders, field):
    return sum(row[field] * row["limit"] * BUY for row in orders if row[field] > 0)


def plan_view(ledger, orders) -> dict:
    """Проверить и вернуть план, используя только поля до исполнения."""
    key = heading(ledger)
    where = location(key)
    action = ledger.get("action")
    if not action:
        fail(f"{where}/action", "UNKNOWN")
    if action not in ("FULL", "CUT", "STOP"):
        fail(f"{where}/action")
    stopped = action == "STOP"
    planned = {}
    for raw in orders:
        same(heading(raw), key, f"{where}/orders_key")
        row = _plan_issue(raw, where, stopped)
        issue = row["key"]
        if issue in planned:
            fail(f"{where}/{issue}/duplicate")
        planned[issue] = row
    if not planned:
        fail(f"{where}/orders", "UNKNOWN")
    selected = sum(row["selected"] for row in planned.values())
    if selected != 8:
        fail(f"{where}/selected_count", "UNKNOWN" if selected < 8 else "STOP")

    lines = [planned[issue] for issue in sorted(planned)]
    nav, opening = (integer(ledger, field, where) for field in ("nav", "opening"))
    initial = integer(ledger, "initial_reserve", where)
    conditional, required, g80, g10 = (
        integer(ledger, field, where, optional=True) for field in (
            "conditional_reserve", "required", "guarantee80", "guarantee10"
        )
    )
    for field, value in (("conditional_reserve", conditional), ("required", required),
                         ("guarantee80", g80), ("guarantee10", g10)):
        _known_or_blank(value, not stopped, f"{where}/{field}")
    expected_initial = _reserve(lines, "initial")
    same(initial, expected_initial, f"{where}/initial_reserve")
    if expected_initial > opening:
        fail(f"{where}/initial_reserve/opening")
    required_keys = [row["key"] for row in lines if row["required"] == 1]
    if not stopped:
        same(required, len(required_keys), f"{where}/required")
        if key[1] != "ALL" and len(required_keys) > int(key[1]):
            fail(f"{where}/required/budget")
        same(conditional, _reserve(lines, "conditional"), f"{where}/conditional_reserve")
        same(action, "FULL" if all(row["conditional"] == row["initial"] for row in lines) else "CUT",
             f"{where}/action")
    stock = sum(row["old"] * row["mark"] * CENT for row in lines)
    if nav <= 0:
        fail(f"{where}/nav")
    same(nav, opening + stock, f"{where}/nav")
    return dict(model=key[0], budget=key[1], step=key[2], action=action, nav=nav, opening=opening,
                initial_reserve=initial, conditional_reserve=conditional, required=required_keys if not stopped else None,
                guarantee80=g80, guarantee10=g10, positions=lines)


def _order_status(sent, filled, conditional, initial, gate):
    if sent:
        return "FILLED" if filled else "LIMIT_REFUSAL"
    if initial > 0 and gate == "NO_GUARANTEE":
        return "NO_GUARANTEE"
    if conditional > 0 and gate == "SALE_FAILED":
        return "SALE_FAILED"
    if initial > 0:
        return "CUT"
    return "NO_ORDER"


def _posted_issue(raw, line, where, gate) -> dict:
    key = f"{where}/{line['key']}"
    sent, filled = (integer(raw, field, key, low=None) for field in ("sent", "filled"))
    price = integer(raw, "price", key, optional=True, low=1)
    closed = integer(raw, "close", key, low=1)
    after, units, dividend, sale = (integer(raw, field, key) for field in ("after", "units", "dividend", "sale"))
    expected_sent = line["initial"] if line["initial"] < 0 else (line["conditional"] if gate == "ADMITTED" else 0)
    same(sent, expected_sent, f"{key}/sent")
    _known_or_blank(price, sent != 0, f"{key}/price")
    in_limit = price is not None and ((sent > 0 and price <= line["limit"]) or
                                      (sent < 0 and price >= line["limit"]))
    same(filled, sent if in_limit else 0, f"{key}/filled")
    same(after, line["old"] + filled, f"{key}/after")
    same(dividend, line["old"] * units, f"{key}/dividend")
    expected_sale = -filled * price * SELL if filled < 0 and price is not None else 0
    same(sale, expected_sale, f"{key}/sale")
    status = _order_status(sent, filled, line["conditional"], line["initial"], gate)
    return dict(key=line["key"], sent=sent, price=price, filled=filled, after=after, close=closed,
                units=units, dividend=dividend, sale=sale, status=status)


def _exposure(nav, values):
    return (8 * nav - 10 * sum(values), nav - 10 * max(values, default=0))


def audit_transition(ledger, orders, plan=None) -> dict:
    """Сверить сохраненные движения, оценку и лимиты без нового исполнения."""
    plan = plan_view(ledger, orders) if plan is None else plan
    key = heading(ledger)
    where = location(key)
    same(heading(plan), key, f"{where}/plan/key")
    gate = ledger.get("gate")
    if not gate:
        fail(f"{where}/gate", "UNKNOWN")
    if gate not in GATES:
        fail(f"{where}/gate")
    by_key = {row["key"]: row for row in orders}
    lines = plan["positions"]
    if by_key.keys() != {line["key"] for line in lines} or len(by_key) != len(orders):
        fail(f"{where}/plan/positions")
    posted = [_posted_issue(by_key[line["key"]], line, where, gate) for line in lines]
    actual = [row for row in posted if row["filled"]]
    confirmed = [row["key"] for row in posted if row["key"] in (plan["required"] or ()) and row["filled"] < 0]
    if plan["action"] == "STOP":
        same(gate, "NO_GUARANTEE", f"{where}/gate")
        reported_confirmed = integer(ledger, "confirmed", where, optional=True)
        same(reported_confirmed, None, f"{where}/confirmed")
    else:
        same(integer(ledger, "confirmed", where), len(confirmed), f"{where}/confirmed")
        same(gate, "ADMITTED" if len(confirmed) == len(plan["required"]) else "SALE_FAILED", f"{where}/gate")

    mark = {line["key"]: line["mark"] for line in lines}
    turnover_cents = sum(abs(row["filled"]) * row["price"] for row in actual)
    gross = turnover_cents * CENT
    mark_value = sum(abs(row["filled"]) * mark[row["key"]] * CENT for row in actual)
    fee = turnover_cents * FEE
    slippage = sum(row["filled"] * (row["price"] - mark[row["key"]]) * CENT for row in actual)
    paid = sum(row["filled"] * row["price"] * BUY for row in actual if row["filled"] > 0)
    sales = sum(row["sale"] for row in posted)
    earned = sum(row["dividend"] for row in posted)
    reserve = sum(row["sent"] * line["limit"] * BUY for line, row in zip(lines, posted) if row["sent"] > 0)
    if paid > reserve or reserve > plan["opening"]:
        fail(f"{where}/reserve")
    cash = plan["opening"] - paid
    claims = sales + earned
    old_values = [line["old"] * line["mark"] * CENT for line in lines]
    trade_values = [row["after"] * mark[row["key"]] * CENT for row in posted]
    close_values = [row["after"] * row["close"] * CENT for row in posted]
    stock = sum(close_values)
    revaluation = stock - sum(trade_values)
    before_rights = cash + sales + sum(trade_values)
    nav = cash + claims + stock
    same(before_rights, plan["nav"] - slippage - fee, f"{where}/before_rights/nav")
    same(nav, plan["nav"] + revaluation - slippage - fee + earned, f"{where}/nav_identity")
    checks = dict(reserve=reserve, orders=sum(row["sent"] != 0 for row in posted), fills=len(actual),
                  gross=gross, mark_value=mark_value, fee=fee, slippage=slippage, earned=earned,
                  revaluation=revaluation, paid=paid, sales=sales, cash=cash, claims=claims, nav_after=nav)
    for label, amount, values in (("old", plan["nav"], old_values), ("before_rights", before_rights, trade_values),
                                  ("trade", before_rights + earned, trade_values), ("close", nav, close_values)):
        cap80, cap10 = _exposure(amount, values)
        checks[f"{label}80"] = cap80
        checks[f"{label}10"] = cap10
    for field, value in checks.items():
        same(integer(ledger, field, where, low=None), value, f"{where}/{field}")
    if gate == "ADMITTED" and (checks["before_rights80"] < plan["guarantee80"]
                               or checks["before_rights10"] < plan["guarantee10"]):
        fail(f"{where}/guarantee")
    positions = {row["key"]: dict(quantity=row["after"], mark=row["close"]) for row in posted if row["after"]}
    return dict(**checks, gate=gate, confirmed=confirmed if plan["action"] != "STOP" else None,
                stock=stock, positions=positions, issues=posted)


def check_link(plan, previous):
    """Сверить перенос позиций, отметок и денежных средств."""
    where = location((plan["model"], plan["budget"], plan["step"]))
    old = {row["key"]: dict(quantity=row["old"], mark=row["mark"]) for row in plan["positions"] if row["old"]}
    if plan["step"] == 0:
        same(previous, None, f"{where}/link")
        same(old, {}, f"{where}/link/old")
        same(plan["opening"], FIRST_CASH, f"{where}/link/opening")
        same(plan["nav"], FIRST_CASH, f"{where}/link/nav")
        return {"cash_before_release": FIRST_CASH, "released_claims": 0}
    if previous is None:
        fail(f"{where}/link", "UNKNOWN")
    for issue in sorted(old.keys() | previous["positions"].keys()):
        same(old.get(issue), previous["positions"].get(issue), f"{where}/link/{issue}")
    same(plan["opening"], previous["cash"] + previous["claims"], f"{where}/link/opening")
    same(plan["nav"], previous["nav_after"], f"{where}/link/nav")
    return {"cash_before_release": previous["cash"], "released_claims": previous["claims"]}


def next_account(step, posted):
    if step == LAST:
        return None
    return dict(step=step + 1, opening=posted["cash"] + posted["claims"],
                nav=posted["nav_after"], positions=posted["positions"])
