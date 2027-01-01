"""Денежные требования в переходе учебного счета R184"""

from r184 import feed


def _proofs(values, expected, label):
    feed.require(values is not None, label, "UNKNOWN")
    feed.require(type(values) is dict, label)
    feed.require(values.keys() <= expected.keys(), "лишний ключ " + label)
    feed.require(values.keys() == expected.keys(), "неполные сведения " + label, "UNKNOWN")


def _sale_net(line, held):
    feed.exact(line, ("qty", "price", "fee", "net"))
    qty = line["qty"]
    feed.require(qty is not None, "нет количества продажи", "UNKNOWN")
    feed.require(type(qty) is int and -held <= qty <= 0, "количество продажи")
    fee, net = feed.integer(line["fee"]), feed.integer(line["net"])
    if qty:
        cents = -qty * feed.integer(line["price"], 1)
    else:
        feed.require(line["price"] is None, "цена при отказе")
        cents = 0
    expected_fee = feed.FEE_BP * cents
    feed.require(fee == expected_fee and net == cents * feed.CENT - fee, "сумма продажи")
    return net


def events(ctx, sales, credits, dividends):
    """Перенести старые требования и начислить новые по фактам текущего шага"""
    feed.require(ctx is not None, "нет снимка", "UNKNOWN")
    feed.require(type(ctx) is dict, "формат снимка")
    step = feed.integer(ctx.get("step"), 72)
    cash, old, claims, marks = (ctx.get(key) for key in ("cash", "old", "claims", "marks"))
    feed.check_bar(dict(step=step, active=[], marks=marks), step)
    feed.require(
        feed.check_state(step, cash, old, claims, marks) == feed.integer(ctx.get("nav"), 1),
        "NAV снимка",
    )
    _proofs(credits, claims, "погашения")
    _proofs(dividends, old, "дивиденды")
    feed.require(sales is not None, "нет ответов о продажах", "UNKNOWN")
    feed.require(type(sales) is dict and sales.keys() <= old.keys(), "бумаги продажи")

    carried = {}
    credited = 0
    for claim, amount in claims.items():
        flag = credits[claim]
        feed.require(flag is not None, "погашение", "UNKNOWN")
        feed.require(type(flag) is bool, "признак погашения")
        if flag:
            credited += amount
        else:
            carried[claim] = amount

    earned = 0
    for name, qty in old.items():
        amount = qty * feed.integer(dividends[name])
        if amount:
            carried[f"{step}/D/{name}"] = amount
            earned += amount

    sales_net = 0
    for name, line in sales.items():
        amount = _sale_net(line, old[name])
        if amount:
            carried[f"{step}/S/{name}"] = amount
            sales_net += amount

    return dict(claims=carried, credited=credited, earned=earned, sales_net=sales_net)


def _context(step, cash, old, claims, marks):
    nav = feed.check_state(step, cash, old, claims, marks)
    return dict(step=step, cash=cash, old=old, claims=claims, marks=marks, nav=nav)


def _timeline(ctx, ex, end, final_positions, delay, debit):
    due = {key for key, paid in end["credits"].items() if paid}
    post_buy_cash = ctx["cash"] + sum(line["net"] for line in ex["buys"].values())
    current = ctx
    points = []
    for offset in range(4):
        credits = {key: key in due and offset == delay for key in current["claims"]}
        sales = ex["sales"] if offset == 0 else {}
        dividends = end["dividends"] if offset == 0 else dict.fromkeys(current["old"], 0)
        payments = events(current, sales, credits, dividends)

        cash = (post_buy_cash if offset == 0 else current["cash"]) + payments["credited"]
        current = _context(
            current["step"] + 1, cash, final_positions, payments["claims"], end["next"]["marks"],
        )
        points.append(dict(
            signal_step=current["step"], cash=cash, nav=current["nav"], buyable_c=cash // debit,
            credited_at_previous_close=payments["credited"], claims=current["claims"],
        ))
    return points


def _status(ctx, sales, credits, dividends):
    try:
        events(ctx, sales, credits, dividends)
    except ValueError as exc:
        return str(exc).split(maxsplit=1)[0]
    return "OK"


def study():
    """Проверить ручной пакет и сравнить три допущения о сроке старого права"""
    ctx = feed.snapshot(feed.initial())
    ex, end = feed.example(), feed.closing()
    feed.require(end["step"] == ctx["step"], "шаг закрытия")
    feed.check_bar(end["next"], ctx["step"] + 1, ctx["marks"])
    payments = events(ctx, ex["sales"], end["credits"], end["dividends"])
    feed.require(payments == ex["payments"], "контроль ручного пакета")

    old = ctx["old"].copy()
    for lines in (ex["sales"], ex["buys"]):
        for name, line in lines.items():
            old[name] = old.get(name, 0) + line["qty"]
    final_positions = {name: qty for name, qty in old.items() if qty}
    mark = end["next"]["marks"]["TEST_C"]
    limit = mark + mark * feed.BAND_BP // 10_000
    debit = limit * (feed.CENT + feed.FEE_BP)
    timelines = {str(delay): _timeline(ctx, ex, end, final_positions, delay, debit) for delay in (0, 1, 3)}

    actual = timelines["0"][0]
    delayed = timelines["1"][0]
    basis = {}
    for name, qty in ctx["old"].items():
        rate = end["dividends"][name]
        final_qty = final_positions.get(name, 0)
        basis[name] = dict(
            per_share=rate, opening_qty=qty, closing_qty=final_qty,
            opening_amount=qty * rate, closing_amount=final_qty * rate,
        )
    closing_earned = sum(row["closing_amount"] for row in basis.values())

    next_ctx = _context(
        actual["signal_step"], actual["cash"], final_positions, payments["claims"], end["next"]["marks"],
    )
    repeat = dict.fromkeys(payments["claims"], False)
    repeat.update({claim: True for claim, paid in end["credits"].items() if paid})
    return dict(
        step=ctx["step"], opening_cash=ctx["cash"], opening_claims=ctx["claims"], payments=payments,
        limit_cents=limit, debit_per_share=debit, timelines=timelines,
        cash_effect_at_next_signal=actual["cash"] - delayed["cash"],
        shares_effect_at_next_signal=actual["buyable_c"] - delayed["buyable_c"],
        dividend_basis=basis,
        wrong_earned_at_closing_qty=closing_earned,
        accrual_error=closing_earned - payments["earned"],
        controls=dict(
            missing_credit=_status(ctx, ex["sales"], {}, end["dividends"]),
            missing_zero_rate=_status(
                ctx, ex["sales"], end["credits"],
                {name: rate for name, rate in end["dividends"].items() if rate},
            ),
            repeated_credit=_status(next_ctx, {}, repeat, dict.fromkeys(final_positions, 0)),
        ),
    )
