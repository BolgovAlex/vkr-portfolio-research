"""Annual S07 decisions along joint S06 price paths with an isolated reserve."""

from concurrent.futures import ProcessPoolExecutor
from traceback import format_exc

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s06_paths import path_factors
from tools.s06_scenarios import PROTOCOL as S06, joint_blocks, load_frozen_inputs
from tools.s07.allocation import portfolio_gross, portfolio_objective, solve_allocation
from tools.s07.run import PROTOCOL as S07, inputs as s07_inputs
from tools.stage_close.s03 import load_json


def origin_inputs(origin):
    control = load_json(S07)
    cases, receipts = s07_inputs(control)
    case = next(case for case in cases if case['origin'] == origin)
    rule = load_json(S06)
    calendar, roster, prices, _ = load_frozen_inputs(rule)
    signal = pd.Timestamp(origin)
    names = roster.loc[roster.signal_date.eq(signal)].set_index('security_id').loc[list(case['keys'])]
    subset = names.index.get_indexer(case['narrow_keys'])
    assert (subset >= 0).all()
    end = calendar.index.get_loc(signal) + 1
    history = np.ascontiguousarray(prices[names.provider_ticker].iloc[end-rule['historical_sessions']:end].to_numpy())
    (returns, probabilities), _ = joint_blocks(history, rule['horizon_sessions'], rule['recency_half_life_sessions'],
                                              rule['common_mean_shrinkage'])
    np.testing.assert_array_equal(probabilities, case['probabilities'])
    return {'keys': case['narrow_keys'], 'history': np.ascontiguousarray(history[:, subset]),
            'realization_law': np.ascontiguousarray(returns[:, subset]),
            'optimization_law': case['narrow'], 'probabilities': probabilities,
            'fee': control['base_fee_bps'] / 10000, 'name_limit': control['equity_cap'],
            'caps': (control['regular_risky_cap'], control['stress_risky_cap']),
            'stress_steps': control['stress_steps'], 'threshold': control['rule_grid']['utility_5bp']['threshold']}, receipts


def make_factors(context, horizon, block, count, seed):
    if not (horizon > 0 and block > 0 and horizon % block == 0):
        raise ValueError('Horizon must be a positive whole number of policy blocks')
    return path_factors(context['history'], context['realization_law'], block, horizon // block, count, seed)


def trade_plan(snapshot_weights, cap, context, *, first=False):
    returns, probabilities, fee = (context[key] for key in ('optimization_law', 'probabilities', 'fee'))
    limit = context['name_limit']
    solution = solve_allocation('kelly', returns, probabilities, max_weight=limit, max_risky_weight=cap,
                                current_weights=snapshot_weights, fee_rate=fee)
    if not solution.success:
        raise RuntimeError(f'{solution.status}: {solution.message}')
    gross_before = portfolio_gross(returns, snapshot_weights)
    gross_after = portfolio_gross(returns, solution.weights, current_weights=snapshot_weights, fee_rate=fee)
    gain = portfolio_objective('kelly', gross_after, probabilities) - portfolio_objective('kelly', gross_before, probabilities)
    breach = snapshot_weights.max() > limit + 2e-9 or snapshot_weights.sum() > cap + 2e-9
    if solution.turnover < 1e-12:
        if breach:
            raise RuntimeError('Mandated limit restoration produced no sellable change')
        return snapshot_weights, 'no_delta', gain, solution.optimality_gap
    if breach:
        return solution.weights, 'risk_override', gain, solution.optimality_gap
    if first:
        return solution.weights, 'initial_entry', gain, solution.optimality_gap
    if gain > context['threshold']:
        return solution.weights, 'utility_trade', gain, solution.optimality_gap
    return snapshot_weights, 'utility_hold', gain, solution.optimality_gap


def sleeve_path(price_factors, context, block, *, audit=False):
    """Price factors are successive closing levels, with next Open = previous Close."""
    if (price_factors.ndim != 2 or price_factors.shape[1] != len(context['keys']) or
            not np.isfinite(price_factors).all() or (price_factors <= 0).any() or len(price_factors) % block):
        raise ValueError('Missing, nonpositive or misaligned prices on scenario path')
    prices = np.vstack([np.ones(price_factors.shape[1]), price_factors])
    wealth = np.ones(len(prices))
    units = np.zeros(price_factors.shape[1])
    money = 1.0
    turnover = fees = 0.0
    stats = {'initial_entry': 0, 'risk_override': 0, 'utility_trade': 0, 'utility_hold': 0, 'no_delta': 0}
    trace = []
    for signal in range(0, len(wealth) - 1, block):
        step = signal // block + 1
        cap = context['caps'][int(step in context['stress_steps'])]
        open_prices = prices[signal]
        invested = units * open_prices
        open_nav = money + invested.sum()
        if open_nav <= 0 or abs(open_nav - wealth[signal]) > 2e-11:
            raise RuntimeError('Nonpositive or inconsistent opening NAV')
        current = invested / open_nav
        if step == 1 and 'initial_plan' in context:
            target, reason, gain, gap = context['initial_plan']
        else:
            target, reason, gain, gap = trade_plan(current, cap, context, first=step == 1)
        new_units = target * open_nav / open_prices
        traded = float(np.abs(new_units - units) @ open_prices)
        cost = context['fee'] * traded
        money -= float((new_units - units) @ open_prices + cost)
        units = new_units
        post_nav = open_nav - cost
        weights_after = units * open_prices / post_nav
        if (money < -1e-12 or weights_after.sum() > cap + 2e-9 or
                weights_after.max() > context['name_limit'] + 2e-9 or np.min(units) < -1e-12):
            raise RuntimeError('Fee-aware execution breached a hard limit')
        wealth[signal + 1:signal + block + 1] = money + prices[signal + 1:signal + block + 1] @ units
        if not np.isfinite(wealth[signal + 1:signal + block + 1]).all() or (wealth[signal + 1:signal + block + 1] <= 0).any():
            raise RuntimeError('Missing or nonpositive NAV after execution')
        if step == 1:
            hold_units = units.copy()
            hold_cash = money
        turnover += traded / open_nav
        fees += cost
        stats[reason] += 1
        if audit:
            trace.append({'step': step, 'open_nav': open_nav, 'end_nav': wealth[signal + block], 'cash': money,
                          'risk_cap': cap, 'cost': cost, 'traded': traded, 'reason': reason, 'gain': gain,
                          'solver_gap': gap, 'positions': units.tolist()})
    hold = np.r_[1.0, hold_cash + price_factors @ hold_units]
    return wealth, hold, {'turnover': turnover, 'fees_fraction_of_initial_active': fees, **stats}, trace


def chunk(payload):
    start, factors, context, block = payload
    result = []
    with threadpool_limits(1):
        for index, sample in enumerate(factors, start):
            try:
                wealth, hold, stats, _ = sleeve_path(sample, context, block)
                result.append((index, wealth, hold, stats, None))
            except Exception:
                result.append((index, None, None, None, format_exc()))
    return result


def simulate_sleeves(context, horizon, block, count, seed, workers):
    factors, draws = make_factors(context, horizon, block, count, seed)
    context = dict(context)
    initial = np.zeros(len(context['keys']))
    context['initial_plan'] = trade_plan(initial, context['caps'][0], context, first=True)
    width = int(np.ceil(count / min(count, workers * 2)))
    payloads = [(start, factors[start:start + width], context, block) for start in range(0, count, width)]
    if workers == 1:
        groups = [chunk(payload) for payload in payloads]
    else:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            groups = list(executor.map(chunk, payloads))
    wealth = np.full((count, horizon + 1), np.nan)
    holds = np.full_like(wealth, np.nan)
    stats = [None] * count
    failures = {}
    for group in groups:
        for index, path, hold, diagnostics, error in group:
            if error is not None:
                failures[index] = error
            else:
                wealth[index], holds[index], stats[index] = path, hold, diagnostics
    return wealth, holds, draws, stats, failures
