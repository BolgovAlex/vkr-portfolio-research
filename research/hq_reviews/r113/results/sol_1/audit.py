"""Денежная сверка по сохраненным строкам без новых переходов TEST."""

from collections import Counter


CENT = 10_000
CENT_FEE = 3
OPENING = 100_000 * 1_000_000
GATES = ("ADMITTED", "SALE_FAILED", "NO_GUARANTEE")
STAGES = ("old", "before_rights", "trade", "close")
LIMITS = ("80", "10")


def _match(row, fields):
    for field, expected in fields.items():
        if row[field] != expected:
            row_key = f'{row["model"]}/{row["step"]}'
            if "key" in row:
                row_key += f'/{row["key"]}'
            raise ValueError(f"STOP: {row_key} {field} {row[field]} вместо {expected}")


def order_money(order, blocked):
    key = f'{order["model"]}/{order["step"]}/{order["key"]}'
    active, selected = order["active"], order["selected"]
    old, target, after = order["old"], order["target"], order["after"]
    initial, allowed, sent, filled = (order[f] for f in ("initial", "conditional", "sent", "filled"))
    mark, limit, price, close = (order[f] for f in ("mark", "limit", "price", "close"))
    required = order["required"]
    if (active not in (0, 1) or selected not in (0, 1) or selected > active
            or min(mark, close) <= 0 or min(old, target, after, order["units"]) < 0
            or (not selected and target != 0)):
        raise ValueError(f"STOP: нарушены признаки позиции {key}")
    expected_limit = None
    if initial:
        expected_limit = mark + mark // 1000 if initial > 0 else mark - mark // 1000
    if limit != expected_limit or (price is None) != (sent == 0) or (price is not None and price <= 0):
        raise ValueError(f"STOP: нарушены поля лимита или цены {key}")
    if initial < 0:
        if sent != initial or allowed != initial or -initial > old:
            raise ValueError(f"STOP: изменена исходная продажа {key}")
    elif not 0 <= sent <= allowed <= initial or sent != (0 if blocked else allowed):
        raise ValueError(f"STOP: нарушена подача покупки {key}")
    if required not in (None, 0, 1) or (required == 1 and sent >= 0):
        raise ValueError(f"STOP: неверный признак обязательной продажи {key}")

    executed = 0
    if (sent > 0 and price <= limit) or (sent < 0 and price >= limit):
        executed = sent
    bought = max(filled, 0)
    sold = max(-filled, 0)
    executed_price = price if filled else 0
    buy_turn = bought * executed_price
    sell_turn = sold * executed_price
    buy_refused = sent > 0 and filled == 0
    sale_refused = sent < 0 and filled == 0
    rights = old * order["units"]
    sales = sell_turn * (CENT - CENT_FEE)
    price_notional = (buy_turn + sell_turn) * CENT
    _match(order, dict(filled=executed, after=old + executed, dividend=rights, sale=sales))
    reserve_multiplier = (CENT + CENT_FEE) * (limit if limit else 0)
    return dict(
        old_mark=old * mark * CENT, after_mark=after * mark * CENT, after_close=after * close * CENT,
        orders=int(sent != 0), fills=int(filled != 0), buy_orders=int(sent > 0), buy_fills=int(filled > 0),
        sale_orders=int(sent < 0), sale_fills=int(filled < 0), sale_refusals=int(sale_refused),
        buy_refusals=int(buy_refused), required_sales=int(required == 1),
        confirmed_sales=int(required == 1 and filled != 0),
        required_refusals=int(required == 1 and sale_refused),
        buy_refused_shares=sent if buy_refused else 0, sale_refused_shares=-sent if sale_refused else 0,
        retained_exit_shares=old if sale_refused and sent == -old and target == 0 else 0,
        retained_exit_names=int(sale_refused and sent == -old and target == 0),
        protection_cut_shares=max(initial, 0) - max(allowed, 0),
        gate_cut_shares=max(allowed, 0) - max(sent, 0),
        sold_shares=sold, bought_shares=bought, gross=price_notional,
        mark_value=abs(filled) * mark * CENT, fee=(buy_turn + sell_turn) * CENT_FEE,
        slippage=filled * (executed_price - mark) * CENT, earned=rights,
        revaluation=after * (close - mark) * CENT, paid=buy_turn * (CENT + CENT_FEE), sales=sales,
        initial_reserve=max(initial, 0) * reserve_multiplier,
        conditional_reserve=max(allowed, 0) * reserve_multiplier,
        reserve=max(sent, 0) * reserve_multiplier,
        refused_buy_reserve=sent * reserve_multiplier if buy_refused else 0,
        purchase_price_improvement=bought * reserve_multiplier - buy_turn * (CENT + CENT_FEE),
    )


def limits(nav, assets):
    """Запасы двух лимитов в десятикратных миллионных USD."""
    return 8 * nav - 10 * sum(assets), nav - 10 * max(assets, default=0)


def excess(row, stage):
    over80, over10 = (row[stage + limit] < 0 for limit in LIMITS)
    return {"80": over80, "10": over10, "both": over80 and over10, "any": over80 or over10}


def _gate(row, orders, sums):
    gate, action = row["gate"], row["action"]
    if gate not in GATES or action not in ("FULL", "CUT", "STOP") or (gate == "NO_GUARANTEE") != (action == "STOP"):
        raise ValueError(f'STOP: несовместимый допуск {row["model"]}/{row["step"]}')
    stopped = gate == "NO_GUARANTEE"
    if any((order["required"] is None) != stopped for order in orders.values()):
        raise ValueError(f'STOP: состав обязательных продаж {row["model"]}/{row["step"]}')
    expected = dict(
        conditional_reserve=None if stopped else sums["conditional_reserve"],
        required=None if stopped else sums["required_sales"],
        confirmed=None if stopped else sums["confirmed_sales"],
    )
    _match(row, expected)
    if stopped and sums["conditional_reserve"]:
        raise ValueError(f'STOP: условные покупки без гарантии {row["model"]}/{row["step"]}')
    if (gate == "SALE_FAILED") != (sums["required_refusals"] > 0) or sums["required_sales"] > 1:
        raise ValueError(f'STOP: исполнение обязательных продаж {row["model"]}/{row["step"]}')
    for limit in LIMITS:
        bound = row["guarantee" + limit]
        if (bound is None) != stopped or (gate == "ADMITTED" and not 0 <= bound <= row["before_rights" + limit]):
            raise ValueError(f'STOP: неверная гарантия {limit}, {row["model"]}/{row["step"]}')


def check_step(row, orders, opening, previous_holdings):
    """Сверить деньги, перенос позиции и четыре среза лимитов."""
    actual_holdings = {key: (o["old"], o["mark"]) for key, o in orders.items() if o["old"]}
    if actual_holdings != previous_holdings:
        raise ValueError(f'STOP: нарушен перенос остатков {row["model"]}/{row["step"]}')
    details = {
        key: order_money(order, row["gate"] != "ADMITTED")
        for key, order in orders.items()
    }
    sums = Counter()
    for values in details.values():
        sums.update(values)
    _gate(row, orders, sums)
    cash, claims = opening - sums["paid"], sums["sales"] + sums["earned"]
    nav = opening + sums["old_mark"]
    end = cash + claims + sums["after_close"]
    _match(row, dict(
        opening=opening, nav=nav, cash=cash, claims=claims, nav_after=end,
        **{f: sums[f] for f in (
            "orders", "fills", "gross", "mark_value", "fee", "slippage", "earned", "revaluation",
            "paid", "sales", "initial_reserve", "reserve",
        )},
    ))
    if (cash < 0 or nav <= 0 or end <= 0 or row["reserve"] > opening
            or end != nav + sums["revaluation"] - sums["slippage"] - sums["fee"] + sums["earned"]
            or row["reserve"] - sums["paid"] != sums["refused_buy_reserve"] + sums["purchase_price_improvement"]):
        raise ValueError(f'STOP: нарушен баланс средств {row["model"]}/{row["step"]}')

    before_rights = cash + sums["sales"] + sums["after_mark"]
    for stage, value, asset in (
        ("old", nav, "old_mark"), ("before_rights", before_rights, "after_mark"),
        ("trade", before_rights + sums["earned"], "after_mark"), ("close", end, "after_close"),
    ):
        buffers = limits(value, [d[asset] for d in details.values()])
        _match(row, dict(zip((stage + f for f in LIMITS), buffers, strict=True)))
    holdings = {key: (o["after"], o["close"]) for key, o in orders.items() if o["after"]}
    selected = frozenset(key for key, o in orders.items() if o["selected"] == 1)
    if len(selected) != 8:
        raise ValueError(f'STOP: состав содержит не восемь выпусков {row["model"]}/{row["step"]}')
    return sums, details, cash + claims, holdings, selected


def audit_paths(ledger, orders):
    paths, checked_orders, selected = {}, {}, {}
    for model, records in ledger.items():
        opening, holdings = OPENING, {}
        path = []
        for row in records:
            index = model, row["step"]
            metrics, checked, opening, holdings, chosen = check_step(row, orders[index], opening, holdings)
            extra = dict(
                **{f: metrics[f] for f in (
                    "buy_orders", "buy_fills", "sale_orders", "sale_fills", "buy_refusals", "sale_refusals",
                    "required_refusals", "buy_refused_shares", "sale_refused_shares", "retained_exit_shares",
                    "retained_exit_names", "protection_cut_shares", "gate_cut_shares", "bought_shares",
                    "sold_shares", "refused_buy_reserve", "purchase_price_improvement",
                )},
                economic_cost=row["fee"] + row["slippage"],
                marked_after=metrics["after_mark"], valued_after=metrics["after_close"],
                holdings_after=len(holdings),
            )
            path.append(dict(row, **extra))
            checked_orders[index], selected[index] = checked, chosen
        paths[model] = path
    return paths, checked_orders, selected
