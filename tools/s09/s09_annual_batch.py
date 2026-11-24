"""Batch S09 fixed-roster close-to-close nominal scenario replay.

Arrays use (draw, mark, instrument); all instruments except the last are
equal-weight equity roster members with sorted IDs. The last is SHY. Marks
include origin, while sessions excludes it. Execution and corporate-action
properties may be broadcast over draws. All sale and dividend lags are
indices of supplied sessions, with beyond-horizon receipts retained in NAV.
"""

import numpy as np

from tools.s09.dynamic_cushion import equity_fraction, payout_schedule
from tools.s09.dynamic_cushion_stocks import EPS
from tools.s09.goals_policy import _reserve_at


def replay(
    close,
    volatility,
    reference,
    sale_lag,
    rule,
    *,
    delay,
    dynamic,
    whole=False,
    mode="confirmed_volume",
    volume=True,
    halted=False,
    valuation_only=False,
    unresolved=False,
    split_ratio=1.,
    dividend=0.,
    dividend_pay_day=None,
    trace=False,
):
    """Return one conditional annual record per draw, preserving stopped paths.

    The arrays `close` and `dividend` must have consistent nominal units.
    If supplied prices instead embed total returns, set `dividend` to zero
    and identify the experiment as an analytical proxy in its manifest.
    Non-finite or non-positive Close means unobserved quote. A missing held
    mark or unresolved held action freezes a draw. A missing candidate at a
    calendar signal also stops that draw because membership here is fixed.

    With `trace=True`, output includes per-day scalar values and submitted/
    executed quantities for independent low-volume scalar comparison.
    """
    close = np.asarray(close, dtype=float)
    if close.ndim != 3 or min(close.shape) < 1 or close.shape[2] < 2:
        raise ValueError("close must have date and draw axes, equities and SHY")
    paths, marks, assets = close.shape
    if marks != rule["sessions"] + 1 or delay < 1 or delay >= marks:
        raise ValueError("invalid horizon or execution delay")
    if not np.isfinite(reference) or reference <= 0:
        raise ValueError("reference volatility must be finite and positive")
    if mode not in ("archive_close", "confirmed_volume"):
        raise ValueError("unknown execution mode")
    sale_lag = np.asarray(sale_lag)
    if (sale_lag.shape != (marks,) or not np.issubdtype(sale_lag.dtype, np.integer)
            or np.any(sale_lag < 1)):
        raise ValueError("sale lags require positive integer session counts")
    sale_due = np.minimum(np.arange(marks) + sale_lag, marks)

    vol = np.broadcast_to(volatility, (paths, marks))
    if not np.isfinite(vol).all() or np.any(vol < 0):
        raise ValueError("volatility must be finite and nonnegative")
    volume, halted, valuation_only, unresolved = (
        np.broadcast_to(np.asarray(field, dtype=bool), close.shape)
        for field in (volume, halted, valuation_only, unresolved)
    )
    split_ratio, dividend = (
        np.broadcast_to(np.asarray(field, dtype=float), close.shape)
        for field in (split_ratio, dividend)
    )
    pay_day = None
    if dividend_pay_day is not None:
        pay_day = np.asarray(dividend_pay_day)
        if not np.issubdtype(pay_day.dtype, np.integer):
            raise ValueError("dividend payment requires integer session indices")
        pay_day = np.broadcast_to(pay_day, close.shape)

    initial, fee, band = rule["initial_usd"], rule["fee"], rule["price_limit"]
    spacing = rule["trade_spacing"]
    if initial <= 0 or not 0 <= fee < 1 or not 0 <= band < 1 or spacing < 1:
        raise ValueError("invalid capital, fee, limit band or calendar spacing")
    schedule = payout_schedule(rule)
    cumulative_schedule = schedule.cumsum()
    reserve_rule = {
        "fixed_reserve_usd": 2 * rule["monthly_payment_usd"],
        "rebalance_sessions": spacing,
        "adaptive_extra_sessions": 5,
    }

    units = np.zeros((paths, assets))
    orders = np.zeros_like(units)
    limits = np.zeros_like(units)
    execution_day = np.full(paths, -1)
    order_cash_floor = np.zeros(paths)
    sale_queue = np.zeros((paths, marks + 1))
    dividend_queue = np.zeros_like(sale_queue)
    unsettled_sales = np.zeros(paths)
    unsettled_dividends = np.zeros(paths)
    cash = np.full(paths, initial, dtype=float)
    nav = cash.copy()
    paid = np.zeros(paths)
    on_time = np.zeros(paths)
    arrears = np.zeros(paths)
    ever_late = np.zeros(paths, dtype=bool)
    total_fees = np.zeros(paths)
    total_turnover = np.zeros(paths)
    loss_high = np.zeros(paths)
    peak_arrears = np.zeros(paths)
    unit = np.ones(paths)
    unit_peak = unit.copy()
    drawdown = np.zeros(paths)
    stop_day = np.full(paths, -1)
    stop_reason = np.full(paths, "", dtype="U25")
    columns = (
        "nav", "cash", "equity", "shy", "paid", "paid_on_time", "arrears",
        "unsettled_sales", "dividend_receivables", "new_dividends", "settled_sales",
        "settled_dividends", "fees", "turnover", "allocation", "unit_nav", "reserve",
    )
    if trace:
        daily = {key: np.full((paths, marks), np.nan) for key in columns}
        daily["submitted"] = np.zeros_like(close)
        daily["submitted_limit"] = np.zeros_like(close)
        daily["fills"] = np.zeros_like(close)

    for day in range(marks):
        quote = close[:, day, :]
        known = np.isfinite(quote) & (quote > 0)
        quote = np.where(known, quote, 0.)
        error = ((units > EPS) & unresolved[:, day, :]).any(axis=1)
        missing = ((units > EPS) & ~known).any(axis=1)
        active = stop_day < 0
        stop_reason[active & error] = "unresolved_held_event"
        stop_reason[active & ~error & missing] = "missing_held_mark"
        stop_day[active & (error | missing)] = day
        active = stop_day < 0
        valid_units = active[:, None] & (units > EPS)
        ratios = split_ratio[:, day, :]
        accruals = dividend[:, day, :]
        invalid_ratio = ~np.isfinite(ratios) | (ratios <= 0)
        invalid_dividend = ~np.isfinite(accruals) | (accruals < 0)
        if (valid_units & (invalid_ratio | invalid_dividend)).any():
            raise ValueError("invalid corporate-action data for held position")
        units *= np.where(valid_units, ratios, 1.)
        dividends = np.where(valid_units, units * accruals, 0.)
        new_dividend = dividends.sum(axis=1)
        if new_dividend.any():
            if pay_day is None:
                raise ValueError("positive dividend requires an absolute repayment session")
            rows, cols = np.nonzero(dividends)
            settled_at = pay_day[rows, day, cols]
            if (settled_at < day).any():
                raise ValueError("dividend payment precedes accrual")
            np.add.at(dividend_queue, (rows, np.minimum(settled_at, marks)), dividends[rows, cols])
            unsettled_dividends += new_dividend

        sales_settled = np.where(active, sale_queue[:, day], 0.)
        dividends_settled = np.where(active, dividend_queue[:, day], 0.)
        unsettled_sales -= sales_settled
        unsettled_dividends -= dividends_settled
        cash += sales_settled + dividends_settled
        pre = cash + (units * quote).sum(axis=1) + unsettled_sales + unsettled_dividends
        arrears += np.where(active, schedule[day], 0.)
        payment = np.where(active, np.minimum(cash, arrears), 0.)
        timely = np.where(active, np.maximum(payment - (arrears - schedule[day]), 0.), 0.)
        paid += payment
        on_time += timely
        ever_late |= active & (timely + EPS < schedule[day])
        arrears -= payment
        cash -= payment

        due = (execution_day == day) & active
        new_fees = np.zeros(paths)
        turnover_day = np.zeros(paths)
        if due.any():
            allowed = known & ~halted[:, day, :] & ~valuation_only[:, day, :] & ~unresolved[:, day, :] & (ratios == 1.)
            if mode == "confirmed_volume":
                allowed &= volume[:, day, :]
            else:
                allowed[:, -1] &= volume[:, day, -1]
            price_ok = np.where(orders > 0., quote <= limits + EPS, quote >= limits - EPS)
            accepted = np.where(due[:, None] & allowed & price_ok, orders, 0.)
            spend = (np.maximum(accepted, 0.) * quote * (1. + fee)).sum(axis=1)
            budget = np.maximum(cash - order_cash_floor - arrears, 0.)
            scale = np.minimum(1., np.divide(budget, spend, out=np.ones_like(budget), where=spend > 0.))
            buys = np.maximum(accepted, 0.) * scale[:, None]
            if whole:
                buys = np.floor(buys + EPS)
            sells = np.minimum(np.maximum(-accepted, 0.), units)
            buys = np.where(buys > EPS, buys, 0.)
            sells = np.where(sells > EPS, sells, 0.)
            filled = buys - sells
            if trace:
                daily["fills"][:, day, :] = filled
            units += filled
            units[np.abs(units) <= EPS] = 0.
            spent = (buys * quote).sum(axis=1)
            sold = (sells * quote).sum(axis=1)
            turnover_day = spent + sold
            new_fees = turnover_day * fee
            cash -= spent * (1. + fee)
            sale_queue[:, sale_due[day]] += sold * (1. - fee)
            unsettled_sales += sold * (1. - fee)
            execution_day[due] = -1

        values = units * quote
        equity = values[:, :-1].sum(axis=1)
        shy = values[:, -1]
        new_nav = cash + equity + shy + unsettled_sales + unsettled_dividends
        if (cash[active] < -2e-7).any() or not np.allclose(
            new_nav[active], (pre - payment - new_fees)[active], rtol=0., atol=2e-7
        ) or not np.allclose(
            (paid + arrears)[active], cumulative_schedule[day], rtol=0., atol=2e-7
        ):
            raise AssertionError("daily S09 accounting identity")
        # A full withdrawal ends market exposure without a return on that cash flow.
        after_payment = pre - payment
        price_factor = np.divide(pre, nav, out=np.ones(paths), where=active & (nav > 0.))
        fee_factor = np.divide(
            new_nav, after_payment, out=np.ones(paths), where=active & (after_payment > 0.)
        )
        unit[active] *= (price_factor * fee_factor)[active]
        nav[active] = new_nav[active]
        unit_peak = np.maximum(unit_peak, unit)
        drawdown = np.maximum(drawdown, 1. - unit / unit_peak)
        loss_high = np.maximum(loss_high, initial - nav - paid)
        peak_arrears = np.maximum(peak_arrears, arrears)
        total_fees += new_fees
        total_turnover += turnover_day

        lead = delay + sale_lag[day]
        reserve, _ = _reserve_at(day, lead, schedule, "adaptive", reserve_rule)
        fraction = equity_fraction(nav, paid, vol[:, day], reference, rule, dynamic)
        signal = (execution_day < 0) & active & (day + delay < marks)
        if signal.any():
            target_value = np.maximum(nav - reserve - arrears, 0.)
            target_equity = target_value * fraction
            if day % spacing == 0:
                unavailable = signal & (~known | unresolved[:, day, :]).any(axis=1)
                if unavailable.any():
                    stop_day[unavailable] = day
                    stop_reason[unavailable] = "fixed_roster_unavailable"
                    signal &= ~unavailable
                desired_value = np.repeat((target_equity / (assets - 1))[:, None], assets, axis=1)
                desired_value[:, -1] = target_value * rule["defense_weight"]
                target_units = np.divide(desired_value, quote, out=np.zeros_like(units), where=known)
                if whole:
                    target_units = np.floor(target_units + EPS)
                desired = target_units - units
            else:
                horizon = min(day + lead, marks - 1)
                incoming = sale_queue[:, day + 1:horizon + 1].sum(axis=1)
                trim = np.minimum(equity, np.maximum(equity - target_equity, 0.)) if dynamic else np.zeros(paths)
                hold = 1. - np.divide(trim, equity, out=np.zeros(paths), where=equity > 0.)
                net = 1. - fee
                shortage = np.maximum(reserve + arrears - cash - incoming - trim * net, 0.)
                remaining = (equity + shy - trim) * net
                retention = 1. - np.minimum(
                    1., np.divide(shortage, remaining, out=np.zeros(paths), where=remaining > 0.)
                )
                target_units = units * retention[:, None]
                target_units[:, :-1] *= hold[:, None]
                desired = target_units - units
                if whole:
                    desired = np.trunc(desired)
            desired = np.where(signal[:, None] & (np.abs(desired) > EPS), desired, 0.)
            limit = quote * np.where(desired > 0., 1. + band, 1. - band)
            if whole:
                limit = np.where(desired > 0., np.floor(limit * 100. + EPS), np.ceil(limit * 100. - EPS)) / 100.
            buy_reserve = (np.maximum(desired, 0.) * limit * (1. + fee)).sum(axis=1)
            available = np.maximum(cash - reserve - arrears, 0.)
            factor = np.minimum(1., np.divide(available, buy_reserve, out=np.ones(paths), where=buy_reserve > 0.))
            scaled = np.maximum(desired, 0.) * factor[:, None]
            if whole:
                scaled = np.floor(scaled + EPS)
            new_order = np.where(desired > 0, scaled, desired)
            new_order[np.abs(new_order) <= EPS] = 0.
            submitted = (new_order != 0.).any(axis=1)
            orders[submitted] = new_order[submitted]
            limits[submitted] = limit[submitted]
            order_cash_floor[submitted] = reserve
            execution_day[submitted] = day + delay
            if trace:
                daily["submitted"][:, day, :] = new_order
                daily["submitted_limit"][:, day, :] = np.where(new_order != 0., limit, 0.)
        if trace:
            values = (
                nav, cash, equity, shy, paid, on_time, arrears, unsettled_sales, unsettled_dividends,
                new_dividend, sales_settled, dividends_settled, new_fees, turnover_day,
                fraction, unit, np.full(paths, reserve),
            )
            for name, value in zip(columns, values, strict=True):
                daily[name][active, day] = value[active]

    completed = stop_day == -1
    outcome = {
        "completed": completed,
        "stop_day": stop_day,
        "stop_reason": stop_reason,
        "terminal_loss": np.where(completed, initial - nav - paid, np.nan),
        "terminal_goal_shortfall": np.where(completed, np.maximum(rule["terminal_goal_usd"] - nav + arrears, 0.), np.nan),
        "terminal_nav": np.where(completed, nav, np.nan),
        "paid": paid,
        "paid_on_time": on_time,
        "peak_arrears": peak_arrears,
        "ever_late": ever_late,
        "max_close_loss": loss_high,
        "max_flow_adjusted_drawdown": drawdown,
        "fees": total_fees,
        "turnover": total_turnover,
    }
    if trace:
        outcome["daily"] = daily
    return outcome
