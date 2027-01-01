"""Целые заявки R105 и явные подтверждения учебного пакета R184"""

from fractions import Fraction

from r105.results.sol_4.execution import prepare, prepare_one_cent
from r184 import feed


_BP = 10_000


def _mapping(value, label):
    feed.require(value is not None, label, "UNKNOWN")
    feed.require(type(value) is dict, label)
    return value


def _named(value, label):
    mapping = _mapping(value, label)
    feed.require(all(isinstance(key, str) and feed.ISSUE.fullmatch(key) for key in mapping), "ключ TEST")
    return mapping


def orders(ctx, target):
    """Построить две стороны и резерв по сведениям на сигнале"""
    _mapping(ctx, "сигнал")
    feed.require({"old", "marks", "cash"} <= ctx.keys(), "поля сигнала", "UNKNOWN")
    old = _named(ctx["old"], "остатки")
    marks = _named(ctx["marks"], "отметки")
    target = _named(target, "целевые количества")
    feed.require((old.keys() | target.keys()) <= marks.keys(), "нет отметки", "UNKNOWN")
    for price in marks.values():
        feed.integer(price, 1)
    base = prepare(old, target, ctx["cash"], marks)
    return dict(
        sells={k: list(v) for k, v in base["orders"].items() if v[0] < 0},
        buys={k: list(v) for k, v in base["orders"].items() if v[0] > 0},
        reserve=base["reserve"],
    )


def _pair(value, label):
    feed.require(value is not None, label, "UNKNOWN")
    feed.require(type(value) is list and len(value) == 2, label)
    return value


def _signed(value):
    feed.require(value is not None, "нет количества", "UNKNOWN")
    feed.require(type(value) is int, "подписанное количество")
    return value


def fill(orders, reports):
    """Проверить окончательные ответы по одной стороне и посчитать потоки"""
    _named(orders, "заявки")
    submitted = {}
    for key, order in orders.items():
        qty, limit = _pair(order, "формат заявки")
        qty, limit = _signed(qty), feed.integer(limit, 1)
        feed.require(qty != 0, "нулевая заявка")
        submitted[key] = qty, limit
    feed.require(len({qty > 0 for qty, _ in submitted.values()}) <= 1, "две стороны в одном вызове")

    _named(reports, "ответы")
    feed.require(reports.keys() <= orders.keys(), "ответ без заявки")
    feed.require(orders.keys() <= reports.keys(), "нет ответа по заявке", "UNKNOWN")
    result = {}
    for key in sorted(submitted):
        requested, limit = submitted[key]
        qty, price = _pair(reports[key], "формат ответа")
        qty = _signed(qty)
        feed.require(qty * requested >= 0 and abs(qty) <= abs(requested), "размер исполнения")
        if qty == 0:
            feed.require(price is None, "цена при отказе")
            result[key] = dict(qty=0, price=None, fee=0, net=0)
            continue
        price = feed.integer(price, 1)
        feed.require(qty * (price - limit) <= 0, "цена вне лимита")
        fee = feed.FEE_BP * abs(qty) * price
        result[key] = dict(qty=qty, price=price, fee=fee, net=-feed.CENT * qty * price - fee)
    return result


def _ratio(n, d):
    return str(Fraction(n, d)) if d else None


def _usd(micro):
    whole, fractional = divmod(abs(micro), feed.USD)
    sign = "-" if micro < 0 else ""
    return f"{sign}{whole}.{fractional:06d}"


def _statistics(side, confirmed, marks):
    executed = {k: row for k, row in confirmed.items() if row["qty"]}
    ordered_qty = sum(abs(v[0]) for v in side.values())
    executed_qty = sum(abs(r["qty"]) for r in executed.values())
    ordered_mark = feed.CENT * sum(abs(v[0]) * marks[k] for k, v in side.items())
    filled_mark = feed.CENT * sum(abs(r["qty"]) * marks[k] for k, r in executed.items())
    fill_gross = feed.CENT * sum(abs(r["qty"]) * r["price"] for r in executed.values())
    slippage = feed.CENT * sum(r["qty"] * (r["price"] - marks[k]) for k, r in executed.items())
    fee = sum(r["fee"] for r in confirmed.values())
    return dict(
        submitted_shares=ordered_qty, filled_shares=executed_qty,
        unfilled_shares=ordered_qty - executed_qty,
        fill_pct=_ratio(100 * executed_qty, ordered_qty),
        fill_mark_pct=_ratio(100 * filled_mark, ordered_mark),
        submitted_mark_usd=_usd(ordered_mark), filled_mark_usd=_usd(filled_mark),
        execution_notional_usd=_usd(fill_gross),
        slippage_micro=slippage, slippage_usd=_usd(slippage),
        slippage_bp=_ratio(_BP * slippage, filled_mark),
        fee_micro=fee, fee_usd=_usd(fee), fee_bp_on_execution=_ratio(_BP * fee, fill_gross),
    )


def _one_share_limits(marks, maker):
    one_each = dict.fromkeys(marks, 1)
    cash = sum(m + m // 1000 + 1 for m in marks.values()) * (feed.CENT + feed.FEE_BP)
    buys = maker({}, one_each, cash, marks)["orders"]
    sells = maker(one_each, {}, 0, marks)["orders"]
    return buys, sells


def _rounding(marks):
    buys, sells = _one_share_limits(marks, prepare)
    cent_buys, cent_sells = _one_share_limits(marks, prepare_one_cent)
    rows = {}
    for key, mark in sorted(marks.items()):
        buy, sale = buys[key][1], sells[key][1]
        cent_buy, cent_sale = cent_buys[key][1], cent_sells[key][1]
        rows[key] = dict(
            mark_cents=mark,
            buy_limit_cents=buy, sell_limit_cents=sale,
            buy_distance_bp=_ratio(_BP * (buy - mark), mark),
            sell_distance_bp=_ratio(_BP * (mark - sale), mark),
            one_cent_buy_limit_cents=cent_buy, one_cent_sell_limit_cents=cent_sale,
            one_cent_buy_distance_bp=_ratio(_BP * (cent_buy - mark), mark),
            one_cent_sell_distance_bp=_ratio(_BP * (mark - cent_sale), mark),
        )
    return dict(
        marks=len(rows), rows=rows,
        below_10_bp=[k for k, r in rows.items() if Fraction(r["buy_distance_bp"]) < feed.BAND_BP],
        zero_band=[k for k, r in rows.items() if r["buy_limit_cents"] == r["mark_cents"]],
        one_cent_wider=[k for k, r in rows.items() if r["one_cent_buy_limit_cents"] > r["buy_limit_cents"]],
        one_cent_equal=[k for k, r in rows.items() if r["one_cent_buy_limit_cents"] == r["buy_limit_cents"]],
        one_cent_narrower=[k for k, r in rows.items() if r["one_cent_buy_limit_cents"] < r["buy_limit_cents"]],
    )


def study():
    """Проверить ручной стык и отдельно измерить шаг цены"""
    ctx = feed.snapshot(feed.initial())
    ex = feed.example()
    ticket = orders(ctx, ex["target"])
    feed.require(ticket == ex["ticket"], "контроль заявок")
    sales = fill(ticket["sells"], ex["sale_reports"])
    buys = fill(ticket["buys"], ex["buy_reports"])
    feed.require(sales == ex["sales"] and buys == ex["buys"], "контроль расчетов")
    marks = ctx["marks"]
    buy_orders = ticket["buys"]
    full_buy = fill(buy_orders, {k: list(order) for k, order in buy_orders.items()})
    no_buy = fill(buy_orders, {k: [0, None] for k in buy_orders})
    return dict(
        ticket=ticket, sales=sales, buys=buys,
        execution=dict(
            sells=_statistics(ticket["sells"], sales, marks),
            buys=_statistics(ticket["buys"], buys, marks),
            all=_statistics(ticket["sells"] | ticket["buys"], sales | buys, marks),
        ),
        unspent_buy_reserve_micro=ticket["reserve"] + sum(row["net"] for row in buys.values()),
        buy_confirmation_cases={
            mode: _statistics(buy_orders, confirmed, marks)
            for mode, confirmed in (("full", full_buy), ("partial", buys), ("reject", no_buy))
        },
        rounding=_rounding(marks),
    )
