"""Денежный счет закрытого шага TEST"""

from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r204 import feed


PASS, UNKNOWN = "PASS", "UNKNOWN"


def _need(mapping, key):
    value = mapping.get(key)
    if value is None:
        raise ValueError("UNKNOWN не хватает денежного входа")
    return value


def _int(mapping, key, minimum=0):
    value = _need(mapping, key)
    feed.require(type(value) is int and value >= minimum, "единицы или диапазон")
    return value


def _opening(c):
    step = _int(c, "step")
    initial_cash = _int(c, "cash")
    claims = _need(c, "claims")
    orders = _need(c, "orders")
    holdings = {name: _int(row, "h") for name, row in orders.items()}
    old = {name: qty for name, qty in holdings.items() if qty}
    for key, amount in claims.items():
        parts = key.split("/") if type(key) is str else []
        feed.require(
            len(parts) == 3 and parts[0].isascii() and parts[0].isdecimal()
            and int(parts[0]) < step and parts[1] in ("D", "S")
            and parts[2] in orders and type(amount) is int and amount > 0,
            "прежнее требование",
        )
    equity_start = sum(qty * _int(orders[name], "m", 1) * feed.CENT for name, qty in old.items())
    feed.require(
        equity_start + initial_cash + sum(claims.values()) == _int(c, "start", 1),
        "начальный капитал",
    )
    return step, initial_cash, claims, old


def _trades(c, step, old):
    orders, approved, fills = (_need(c, key) for key in ("orders", "approved", "fills"))
    sales = _need(c, "sales")
    feed.require(orders.keys() == approved.keys() == fills.keys(), "состав ответа")
    feed.require(sales.keys() == {name for name, row in orders.items() if row["s"] < 0}, "состав продаж")
    feed.require(all(fills[name] == row for name, row in sales.items()), "ответ по продаже")

    held = old.copy()
    buy_debit = 0
    receivable = {}
    for name, fill in fills.items():
        qty, fee, net = (_need(fill, key) for key in ("q", "fee", "net"))
        feed.require(all(type(v) is int for v in (qty, fee, net)), "единицы исполнения")
        if qty == 0:
            feed.require(fill.get("price") is None and fee == net == 0, "нулевой ответ")
            continue
        posted = _need(approved[name], "a")
        price = _int(fill, "price", 1)
        limit = _int(orders[name], "limit", 1)
        feed.require(
            type(posted) is int and abs(qty) <= abs(posted) and qty * posted > 0
            and (qty < 0) == (name in sales) and qty * (price - limit) <= 0
            and fee == feed.FEE_BP * abs(qty) * price
            and net == -qty * price * feed.CENT - fee,
            "исполнение или комиссия",
        )
        position = held.get(name, 0) + qty
        feed.require(position >= 0, "отрицательная позиция")
        held[name] = position
        if qty > 0:
            buy_debit -= net
        else:
            receivable[f"{step}/S/{name}"] = net
    return buy_debit, receivable, {name: qty for name, qty in held.items() if qty}


def _confirmed(claims, flags):
    flags = {} if flags is None else flags
    feed.require(type(flags) is dict and flags.keys() <= claims.keys(), "состав зачислений")
    feed.require(all(flag is None or type(flag) is bool for flag in flags.values()), "признак зачисления")
    if flags.keys() != claims.keys() or any(flag is None for flag in flags.values()):
        return None
    return {key: value for key, value in claims.items() if flags[key]}


def _dividends(old, rates):
    rates = {} if rates is None else rates
    feed.require(type(rates) is dict and rates.keys() <= old.keys(), "состав начислений")
    feed.require(
        all(value is None or (type(value) is int and value >= 0) for value in rates.values()),
        "ставка на старую акцию",
    )
    if rates.keys() != old.keys() or any(value is None for value in rates.values()):
        return None
    return {name: qty * rates[name] for name, qty in old.items()}


def _equity(held, marks):
    marks = {} if marks is None else marks
    prices = {name: marks.get(name) for name in held}
    feed.require(
        all(price is None or (type(price) is int and price > 0) for price in prices.values()),
        "цена закрытия",
    )
    if None in prices.values():
        return None
    return sum(qty * prices[name] * feed.CENT for name, qty in held.items())


def _check_closing(c, held, result):
    if c.get("positions") is not None:
        feed.require(
            all(type(qty) is int and qty >= 0 for qty in c["positions"].values())
            and {name: qty for name, qty in c["positions"].items() if qty} == held,
            "остаток акций",
        )
    for key in ("cash_end", "claims_end", "nav"):
        if result[key] is not None and c.get(key) is not None:
            feed.require(result[key] == c[key], "сверка закрытия")


def _close(c, step, old, opening, sales, held, result):
    next_step = _int(c, "next_step")
    feed.require(next_step == step + 1, "порядок этапов")
    result["next_step"] = next_step
    credited_claims = _confirmed(opening, c.get("credits"))
    earned_by_name = _dividends(old, c.get("dividends"))
    price_value = _equity(held, c.get("marks"))
    credited = None if credited_claims is None else sum(credited_claims.values())
    earned = None if earned_by_name is None else sum(earned_by_name.values())
    result.update(
        credited_claims=credited_claims,
        earned_by_name=earned_by_name,
        credited=credited,
        earned=earned,
        equity=price_value,
    )

    cash_before = result["cash_before_credits"]
    if credited is not None:
        result["cash_end"] = cash_before + credited
    if credited is not None and earned is not None:
        accrued = {f"{step}/D/{name}": value for name, value in earned_by_name.items() if value}
        carried = {key: value for key, value in opening.items() if key not in credited_claims}
        result["claims_end"] = carried | sales | accrued
    if price_value is not None and earned is not None:
        result["nav"] = cash_before + price_value + sum(opening.values()) + result["sale_net"] + earned

    opening_total = sum(opening.values())
    claims_end = result["claims_end"]
    result["premature"] = {
        "new_sales": result["sale_net"],
        "new_rights": earned,
        "old_credit_after_buys": credited,
        "old_still_pending": None if credited is None else opening_total - credited,
        "before_buys_confirmed_and_new": (
            None if earned is None or credited is None else result["sale_net"] + earned + credited
        ),
        "before_buys_all_nominal": None if earned is None else result["sale_net"] + earned + opening_total,
        "after_close_counting_claims": None if claims_end is None else sum(claims_end.values()),
    }
    _check_closing(c, held, result)
    if any(result[key] is None for key in ("credited", "earned", "nav")):
        result.update(status=UNKNOWN, reason="неполное подтверждение закрытия")


def cash(c):
    """Восстанавливает кассу, требования и капитал без запуска счета"""
    feed.require(type(c) is dict, "формат шага")
    result = dict.fromkeys((
        "cash_start", "buy_debit", "sale_net", "earned", "credited", "cash_end", "claims_end", "nav",
    ))
    result["status"] = PASS
    try:
        step, initial_cash, opening, old = _opening(c)
        result.update(step=step, cash_start=initial_cash)
        debit, sales, held = _trades(c, step, old)
        before_credits = initial_cash - debit
        feed.require(before_credits >= 0, "покупки превышают доступную кассу до зачислений")
        result.update(
            buy_debit=debit,
            sale_net=sum(sales.values()),
            sales_claims=sales,
            cash_before_credits=before_credits,
        )
        _close(c, step, old, opening, sales, held, result)
    except KeyError:
        result.update(status=UNKNOWN, reason="не хватает поля денежного учета")
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != UNKNOWN:
            raise
        result.update(status=status, reason=reason)
    return result


def _comparison(full_case, other_case, full, other):
    if full["status"] != PASS or other["status"] != PASS:
        return {"status": UNKNOWN}
    feed.require(
        all(
            full_case[key] == other_case[key]
            for key in ("queue", "orders", "approved", "sales", "credits", "dividends", "marks")
        )
        and full["cash_start"] == other["cash_start"] and full["claims_end"] == other["claims_end"],
        "несопоставимые ответы на покупки",
    )
    for name, approved in full_case["approved"].items():
        if approved["a"] <= 0:
            continue
        full_buy, other_buy = full_case["fills"][name], other_case["fills"][name]
        limit = full_case["orders"][name]["limit"]
        feed.require(
            full_buy["q"] == approved["a"] and full_buy["price"] == limit
            and (other_buy["q"] == 0 or other_buy["price"] == limit),
            "размер или цена защищенной покупки",
        )
    cash_retained = full["buy_debit"] - other["buy_debit"]
    equity_change = other["equity"] - full["equity"]
    nav_change = other["nav"] - full["nav"]
    feed.require(
        cash_retained >= 0 and cash_retained == other["cash_end"] - full["cash_end"]
        and nav_change == cash_retained + equity_change,
        "разложение частичного ответа",
    )
    return {
        "status": PASS,
        "cash_retained": cash_retained,
        "equity_change": equity_change,
        "claims_change": 0,
        "nav_change": nav_change,
    }


def _summary(rows):
    known = [row for row in rows if row["status"] == PASS]
    return {
        "cases": len(rows),
        "known": len(known),
        "unknown": len(rows) - len(known),
        "max_premature_before_buys": max(
            (row["premature"]["before_buys_confirmed_and_new"] for row in known), default=None
        ),
        "max_claims_counted_after_close": max(
            (row["premature"]["after_close_counting_claims"] for row in known), default=None
        ),
    }


def study():
    inputs = {c["id"]: c for c in feed.cases()}
    cases = {key: cash(data) for key, data in inputs.items()}
    comparisons = {}
    for model in feed.MODELS:
        full = f"{model}/guard"
        comparisons[model] = {}
        for mode in ("guard_half", "guard_none"):
            other = f"{model}/{mode}"
            comparisons[model][mode] = _comparison(inputs[full], inputs[other], cases[full], cases[other])
    summary = {
        "overall": _summary(list(cases.values())),
        "by_model": {
            model: _summary([row for key, row in cases.items() if key.startswith(model + "/")])
            for model in feed.MODELS
        },
    }
    return {"cases": cases, "summary": summary, "comparisons": comparisons}
