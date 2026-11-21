"""Common allocation and self-financing payout replay for the goals experiment."""

import numpy as np
from scipy.optimize import minimize

from tools.s06_scenarios import joint_blocks
from tools.s07.allocation import solve_allocation


EPS = 1e-7


def payment_schedule(profile, config):
    payments = np.zeros(config['sessions'] + 1)
    spacing = config['rebalance_sessions']
    if profile == 'monthly':
        payments[spacing::spacing] = config['monthly_usd']
    elif profile == 'last':
        payments[-1] = config['monthly_usd'] * (config['sessions'] // spacing)
    elif profile != 'none':
        raise ValueError(f'Unknown payout profile: {profile}')
    return payments


def allocate(history, config):
    historical = np.asarray(history, dtype=float)
    assert historical.ndim == 2 and len(historical) == 253
    (returns, probabilities), _ = joint_blocks(historical, config['allocation_block'], 63,
                                              config['mean_shrinkage'])
    fee = config['commission_per_side']
    cap, name = config['max_risky_weight'], config['max_name_weight']
    gamma = config['markowitz_gamma']
    endpoints = {}
    for method in ('kelly', 'markowitz'):
        result = solve_allocation(method, returns, probabilities, fee_rate=fee, max_weight=name,
                                  max_risky_weight=cap, gamma=gamma)
        if not result.success:
            raise RuntimeError(f'{method}: {result.status}: {result.message}')
        endpoints[method] = result.weights

    # The initial turnover is sum of long-only weights. With riskless cash its fee
    # shifts every scenario by the same amount and leaves the covariance unchanged.
    coefficients = returns - fee
    mean = probabilities @ coefficients
    centered = coefficients - mean
    covariance = centered.T @ (probabilities[:, None] * centered)
    fraction = config['kelly_share_in_hybrid']
    size = historical.shape[1]
    constraint = np.vstack([np.eye(size) + fee * name, np.full(size, 1 + fee * cap)])
    bounds = np.r_[np.full(size, name), cap]

    def loss(weights):
        gross = 1 + coefficients @ weights
        positive = np.maximum(gross, .001)
        # Smooth continuation guards SLSQP trial steps outside the feasible region.
        utility = np.log(positive) + (gross - positive) / positive
        markowitz = mean @ weights - gamma * (weights @ covariance @ weights) / 2
        log_gradient = (probabilities / positive) @ coefficients
        mv_gradient = mean - gamma * (covariance @ weights)
        return (-(fraction * (probabilities @ utility) + (1 - fraction) * markowitz),
                -(fraction * log_gradient + (1 - fraction) * mv_gradient))

    initial = fraction * endpoints['kelly'] + (1 - fraction) * endpoints['markowitz']
    result = minimize(loss, initial, method='SLSQP', jac=True, bounds=[(0, name)] * size,
                      constraints={'type': 'ineq', 'fun': lambda x: bounds - constraint @ x,
                                   'jac': lambda x: -constraint},
                      options={'maxiter': 250, 'ftol': 1e-13})
    if not result.success or np.max(constraint @ result.x - bounds) > 1e-8:
        raise RuntimeError(f'hybrid allocation failed: {result.message}')
    assert (1 + coefficients @ result.x > 0).all()
    assert loss(result.x)[0] <= min(loss(w)[0] for w in endpoints.values()) + 1e-8
    return {**endpoints, 'hybrid': np.maximum(result.x, 0)}


def _market_field(value, shape, default, dtype=float):
    if value is None:
        return np.broadcast_to(np.asarray(default, dtype=dtype), shape)
    return np.broadcast_to(np.asarray(value, dtype=dtype), shape)


def _reserve_at(day, lead, payments, reserve, config):
    near = float(payments[day + 1:day + lead + 1].sum())
    outstanding = payments[day + 1:].sum() > 0
    if not outstanding:
        return near, near
    target = config['fixed_reserve_usd']
    if reserve == 'adaptive' and day:
        window = config['rebalance_sessions'] + lead + config['adaptive_extra_sessions']
        target = float(payments[day + 1:day + window + 1].sum())
    return max(target, near), near


def replay(prices, weights, reserve, payments, config, *, tradable=None, splits=None,
           dividends=None, dividend_pay_day=None, sale_pay_day=None, trace=False):
    """Replay daily marks, next-close orders and scheduled payouts on shared price paths.

    Market fields can be daily by asset or broadcast across paths. Dividend pay days
    are absolute session indices. Sale dates and dividends beyond the horizon stay
    receivables in NAV and unavailable for payments or purchases.
    """
    if reserve not in ('fixed', 'adaptive'):
        raise ValueError(f'Unknown reserve: {reserve}')
    prices = np.asarray(prices, dtype=float)
    if prices.ndim == 2:
        prices = prices[None, ...]
    assert prices.ndim == 3 and np.isfinite(prices).all() and (prices > 0).all()
    paths, days, names = prices.shape
    payments = np.asarray(payments, dtype=float)
    weights = np.asarray(weights, dtype=float)
    assert len(payments) >= days and (payments >= 0).all() and payments[0] == 0
    assert weights.shape == (names,) and (weights >= 0).all() and weights.sum() <= 1 + EPS
    assert not trace or paths == 1
    assert config['execution_delay_sessions'] == 1
    spacing = config['rebalance_sessions']
    settle = config['settlement_sessions']
    days_to_cash = np.arange(days) + settle if sale_pay_day is None else np.asarray(sale_pay_day, dtype=int)
    assert days_to_cash.shape == (days,) and (days_to_cash > np.arange(days)).all()
    cost, band = config['commission_per_side'], config['price_limit']
    start = config['initial_usd']
    allowed = _market_field(tradable, prices.shape, True, bool)
    split = _market_field(splits, prices.shape, 1)
    assert np.isfinite(split).all() and (split > 0).all()
    cash_per_share = _market_field(dividends, prices.shape, 0)
    pay_by = _market_field(dividend_pay_day, prices.shape, days, int)
    assert np.isfinite(cash_per_share).all() and (cash_per_share >= 0).all()
    assert not ((cash_per_share > 0) & (pay_by < np.arange(days)[None, :, None])).any()
    # The last column is the aggregate of all receipts strictly beyond the replay.
    sales_due = np.zeros((paths, days + 1))
    dividends_due = np.zeros_like(sales_due)
    cash = np.full(paths, start, dtype=float)
    units = np.zeros((paths, names))
    submitted = np.zeros_like(units)
    planned_floor = np.zeros(paths)
    receivables, paid, arrears, peak_arrears, paid_on_time, accrued_dividends = (
        np.zeros(paths) for _ in range(6))
    late_count = np.zeros(paths, dtype=int)
    fees, turnover, unit_index, peak, max_dd = (np.zeros(paths) for _ in range(5))
    unit_index.fill(1)
    peak.fill(1)
    previous_nav = cash.copy()
    history = {}

    for day in range(days):
        prices_today = prices[:, day]
        units *= split[:, day]
        rights = units * cash_per_share[:, day]
        rights_total = rights.sum(axis=1)
        if rights_total.any():
            ix_path, ix_name = np.nonzero(rights)
            np.add.at(dividends_due, (ix_path, np.minimum(days, pay_by[ix_path, day, ix_name])),
                      rights[ix_path, ix_name])
        accrued_dividends += rights_total
        settled_sales = sales_due[:, day]
        settled_dividends = dividends_due[:, day]
        receivables += rights_total - settled_sales - settled_dividends
        cash += settled_sales + settled_dividends
        pre_flow = cash + (units * prices_today).sum(axis=1) + receivables

        prior_arrears = arrears.copy()
        arrears += payments[day]
        payment = np.minimum(cash, arrears)
        on_time = np.maximum(payment - prior_arrears, 0)
        paid_on_time += on_time
        late_count += on_time < payments[day] - EPS
        paid += payment
        arrears = np.maximum(arrears - payment, 0)
        peak_arrears = np.maximum(peak_arrears, arrears)
        cash -= payment

        fee_today = np.zeros(paths)
        traded = np.zeros(paths)
        blocked_lines = np.zeros(paths, dtype=int)
        purchase_notional = np.zeros(paths)
        sale_notional = np.zeros(paths)
        if day:
            yesterday = prices[:, day - 1]
            within = np.where(submitted > 0, prices_today <= yesterday * (1 + band),
                              prices_today >= yesterday * (1 - band))
            executable = allowed[:, day] & within & (split[:, day] == 1)
            sells = np.where(executable, np.minimum(units, np.maximum(-submitted, 0)), 0)
            buys = np.where(executable, np.maximum(submitted, 0), 0)
            sale_value = (sells * prices_today).sum(axis=1)
            wanted_buy = (buys * prices_today).sum(axis=1)
            available = np.maximum(cash - planned_floor - arrears, 0)
            scale = np.minimum(1, np.divide(available, wanted_buy * (1 + cost),
                                           out=np.ones(paths), where=wanted_buy > 0))
            buys *= scale[:, None]
            purchase_notional = (buys * prices_today).sum(axis=1)
            sale_notional = sale_value
            sale_claim = (1 - cost) * sale_value
            sales_due[:, min(days, days_to_cash[day])] += sale_claim
            receivables += sale_claim
            cash -= (1 + cost) * purchase_notional
            assert (cash >= -EPS).all()
            np.maximum(cash, 0, out=cash)
            units += buys - sells
            traded = purchase_notional + sale_value
            fee_today = cost * traded
            fees += fee_today
            turnover += traded
            blocked_lines = ((np.abs(submitted) > EPS) & (~executable | ((submitted > 0) &
                             (scale[:, None] < 1 - EPS)))).sum(axis=1)

        marked = units * prices_today
        nav = cash + marked.sum(axis=1) + receivables
        assert (cash >= -EPS).all() and (units >= -EPS).all() and (receivables >= -EPS).all()
        np.testing.assert_allclose(nav, pre_flow - payment - fee_today, rtol=0, atol=2e-6)
        np.testing.assert_allclose(paid + arrears, payments[:day + 1].sum(), rtol=0, atol=2e-7)
        # Mark-to-market then unit redemption at that same unit price, before the close trade fee.
        unit_index *= np.divide(pre_flow, previous_nav, out=np.ones(paths), where=previous_nav > EPS)
        after_flow = pre_flow - payment
        unit_index *= np.divide(nav, after_flow, out=np.ones(paths), where=after_flow > EPS)
        peak = np.maximum(peak, unit_index)
        max_dd = np.maximum(max_dd, 1 - unit_index / peak)
        previous_nav = nav

        credit_day = days_to_cash[day + 1] if day + 1 < days else day + 1 + settle
        reserve_target, near = _reserve_at(day, credit_day - day, payments, reserve, config)
        submitted = np.zeros_like(units)
        planned_floor = np.full(paths, reserve_target)
        if day + 1 < days:
            if day % spacing == 0:
                available_nav = np.maximum(nav - reserve_target - arrears, 0)
                submitted = (available_nav[:, None] * weights - marked) / prices_today
            else:
                next_settlement = min(days, credit_day + 1)
                incoming = (sales_due[:, day + 1:next_settlement] +
                            dividends_due[:, day + 1:next_settlement]).sum(axis=1)
                replenish = reserve_target if reserve == 'adaptive' else near
                gap = np.maximum(replenish + arrears - cash - incoming, 0)
                marked_total = marked.sum(axis=1)
                fraction = np.minimum(1, np.divide(gap, (1 - cost) * marked_total,
                                                   out=np.zeros(paths), where=marked_total > EPS))
                submitted = -units * fraction[:, None]

        if trace:
            values = dict(nav=nav, cash=cash, paid_today=payment, arrears=arrears, fees_today=fee_today,
                          turnover_today=traded, reserve_target=planned_floor, withdrawal=payments[day],
                          settled_sales=settled_sales, settled_dividends=settled_dividends,
                          receivables=receivables, unit_nav=unit_index, failed_lines=blocked_lines,
                          planned_buy=(np.maximum(submitted, 0) * prices_today).sum(axis=1),
                          planned_sell=(np.maximum(-submitted, 0) * prices_today).sum(axis=1),
                          purchase_notional=purchase_notional, sale_notional=sale_notional,
                          new_dividends=rights_total, marked_assets=marked.sum(axis=1))
            for key, value in values.items():
                history.setdefault(key, []).append(float(np.asarray(value).reshape(-1)[0]))

    np.testing.assert_allclose(receivables, sales_due[:, days] + dividends_due[:, days], rtol=0, atol=2e-6)
    net = nav - arrears
    loss = start - nav - paid
    expected = start - payments[:days].sum() - net
    np.testing.assert_allclose(loss, expected, rtol=0, atol=2e-7)
    return dict(terminal_nav=nav, terminal_net=net, paid=paid, paid_on_time=paid_on_time, arrears=arrears,
                late_count=late_count, max_arrears=peak_arrears, fees=fees, turnover=turnover,
                unit_nav=unit_index, max_drawdown=max_dd, wealth_loss=loss, dividends=accrued_dividends,
                shortfall=np.maximum(config['target_usd'] - net, 0), any_late=late_count > 0,
                trace={key: np.asarray(series) for key, series in history.items()})
