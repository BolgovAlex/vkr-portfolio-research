"""Compare the fixed equity sleeve with a cash-flow-adjusted equity cushion."""

from argparse import ArgumentParser
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import beta
from threadpoolctl import threadpool_limits

from tools.s08.risk import empirical_var, expected_shortfall, quantile_bounds
from tools.s09 import dynamic_cushion_inputs as assets
from tools.s09 import goals_cushion_paths as generator
from tools.s09.goals_policy import _reserve_at
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = assets.OUT
PROTOCOL = OUT / 'protocol.json'


def payout_schedule(rule):
    payments = np.zeros(rule['sessions'] + 1)
    payments[rule['trade_spacing']::rule['trade_spacing']] = rule['monthly_payment_usd']
    return payments


def equity_fraction(nav, paid, volatility, reference, rule, dynamic):
    base = rule['equity_reference_weight']
    if not dynamic:
        return np.full_like(nav, base)
    limit = rule['annual_loss_limit_usd']
    cushion = np.maximum(nav + paid - rule['initial_usd'] + limit, 0)
    risk_ratio = reference / np.maximum(reference, volatility)
    return base * np.minimum(rule['equity_max_multiplier'], cushion / limit * risk_ratio)


def replay(prices, cash_gross, prehistory, rule, *, dynamic, delay, settlement, trace=False):
    """Replay fractional proxy units and outstanding cash on common dates."""
    quotes = np.asarray(prices, dtype=float)
    if quotes.ndim == 2:
        quotes = quotes[None, ...]
    count, marks, names = quotes.shape
    assert names == 2 and np.isfinite(quotes).all() and (quotes > 0).all()
    intervals = np.broadcast_to(cash_gross, (count, marks - 1))
    assert np.isfinite(intervals).all() and (intervals > 0).all()
    assert not trace or count == 1
    cost, band = rule['fee'], rule['price_limit']
    initial = rule['initial_usd']
    payments = payout_schedule(rule)
    reserve_config = {'fixed_reserve_usd': 2 * rule['monthly_payment_usd'],
                      'rebalance_sessions': rule['trade_spacing'], 'adaptive_extra_sessions': 5}
    market_returns = np.diff(np.log(quotes[:, :, 0]), axis=1)
    past = np.diff(np.log(prehistory))
    reference = past.std(ddof=1)
    assert reference > 0
    window = rule['volatility_window']
    trailing = np.column_stack([np.broadcast_to(past[-window:], (count, window)), market_returns])
    volatility = sliding_window_view(trailing, window, axis=1).std(axis=-1, ddof=1)
    volatility[:, 0] = reference
    cash = np.full(count, initial, dtype=float)
    units = np.zeros((count, names))
    order = np.zeros_like(units)
    offer = np.ones_like(units)
    execution = np.full(count, -1, dtype=int)
    buy_floor = np.zeros(count)
    credits = np.zeros((count, marks + 1))
    credit_nav, paid, paid_on_time, arrears, max_arrears, interest, fees, turnover, dd = (
        np.zeros(count) for _ in range(9))
    late_days = np.zeros(count, dtype=int)
    cushion_breach_days = np.zeros(count, dtype=int)
    last_nav = cash.copy()
    index = peak = np.ones(count)
    rows = []

    for day in range(marks):
        quote = quotes[:, day]
        if day:
            earned = cash * (intervals[:, day - 1] - 1)
            cash += earned
            interest += earned
        cash += credits[:, day]
        credit_nav -= credits[:, day]
        pre = cash + (units * quote).sum(axis=1) + credit_nav
        overdue_before = arrears.copy()
        arrears += payments[day]
        payout = np.minimum(cash, arrears)
        on_time = np.maximum(payout - overdue_before, 0)
        paid_on_time += on_time
        late_days += on_time < payments[day] - 1e-7
        cash -= payout
        arrears -= payout
        paid += payout
        max_arrears = np.maximum(max_arrears, arrears)

        executable = ((execution == day)[:, None]
                      & np.where(order > 0, quote <= offer * (1 + band), quote >= offer * (1 - band)))
        sells = np.where(executable, np.minimum(units, np.maximum(-order, 0)), 0.)
        buys = np.where(executable, np.maximum(order, 0), 0.)
        sell = (sells * quote).sum(axis=1)
        demand = (buys * quote).sum(axis=1)
        scale = np.minimum(1., np.divide(np.maximum(cash - buy_floor - arrears, 0), demand * (1 + cost),
                                        out=np.ones(count), where=demand > 0))
        buys *= scale[:, None]
        buy = (buys * quote).sum(axis=1)
        units += buys - sells
        cash -= buy * (1 + cost)
        assert (cash >= -1e-7).all()
        cash = np.maximum(cash, 0)
        claim = sell * (1 - cost)
        credits[:, min(marks, day + settlement)] += claim
        credit_nav += claim
        traded = buy + sell
        fees += cost * traded
        turnover += traded
        marked = units * quote
        nav = cash + marked.sum(axis=1) + credit_nav
        np.testing.assert_allclose(nav, pre - payout - cost * traded, rtol=0, atol=2e-6)
        np.testing.assert_allclose(paid + arrears, payments[:day + 1].sum(), rtol=0, atol=2e-6)
        index = index * (pre / last_nav) * (nav / (pre - payout))
        peak = np.maximum(peak, index)
        dd = np.maximum(dd, 1 - index / peak)
        last_nav = nav
        cushion = nav + paid - initial + rule['annual_loss_limit_usd']
        cushion_breach_days += cushion < 0

        reserve, _ = _reserve_at(day, delay + settlement, payments, 'adaptive', reserve_config)
        fraction = equity_fraction(nav, paid, volatility[:, day], reference, rule, dynamic)
        available_nav = np.maximum(nav - reserve - arrears, 0)
        target_stock = available_nav * fraction
        execution[execution == day] = -1
        free = execution < 0
        if day % rule['trade_spacing'] == 0:
            target = np.column_stack([target_stock, available_nav * rule['defense_weight']])
            desired = (target - marked) / quote
        else:
            proposed = np.maximum(marked[:, 0] - target_stock, 0) if dynamic else np.zeros(count)
            remaining = marked.copy()
            remaining[:, 0] -= proposed
            inbound = credits[:, day + 1:min(marks, day + delay + settlement + 1)].sum(axis=1)
            shortage = np.maximum(reserve + arrears - cash - inbound - proposed * (1 - cost), 0)
            inventory = (1 - cost) * remaining.sum(axis=1)
            portion = np.minimum(1, np.divide(shortage, inventory, out=np.zeros(count), where=inventory > 0))
            delta = remaining * portion[:, None]
            delta[:, 0] += proposed
            desired = -delta / quote
        put = free & (np.abs(desired).sum(axis=1) > 1e-8) & (day + delay < marks)
        order[put], offer[put] = desired[put], quote[put]
        execution[put], buy_floor[put] = day + delay, reserve
        if trace:
            rows.append((day, nav[0], cash[0], paid[0], arrears[0], cushion[0], fraction[0],
                         marked[0, 0], marked[0, 1], (cost * traded)[0], index[0], execution[0],
                         order[0, 0] if execution[0] >= 0 else 0., order[0, 1] if execution[0] >= 0 else 0.))

    np.testing.assert_allclose(credit_nav, credits[:, -1], rtol=0, atol=2e-6)
    return {'terminal_net': nav - arrears, 'loss': initial - nav - paid,
            'shortfall': np.maximum(rule['terminal_goal_usd'] - (nav - arrears), 0),
            'paid_on_time': paid_on_time, 'late_days': late_days, 'max_arrears': max_arrears,
            'interest': interest, 'fees': fees, 'turnover': turnover, 'drawdown': dd,
            'cushion_breach_days': cushion_breach_days,
            'trace': pd.DataFrame(rows, columns=['day', 'nav', 'cash', 'cumulative_paid', 'arrears', 'cushion',
                'target_equity_fraction', 'equity_value', 'fund_value', 'daily_fees', 'unit_nav',
                'next_execution', 'pending_equity_units', 'pending_fund_units']) if trace else None}


def scenario_stats(outcome, rule):
    losses = outcome['loss']
    n = len(losses)
    late = int(np.count_nonzero(outcome['late_days']))
    upper = quantile_bounds(losses, .99, .95).upper_one_sided
    return {'paths': n, 'var95': empirical_var(losses, .95), 'var99': empirical_var(losses, .99),
            'var99_upper': upper, 'es99': expected_shortfall(losses, .99),
            'meets_var_limit': upper <= rule['annual_loss_limit_usd'],
            'loss_limit_exceedance_rate': float(np.mean(losses > rule['annual_loss_limit_usd'])),
            'mean_shortfall': outcome['shortfall'].mean(),
            'mean_drawdown': outcome['drawdown'].mean(),
            'mean_fees': outcome['fees'].mean(), 'mean_interest': outcome['interest'].mean(),
            'late_probability': late / n,
            'late_upper': float(beta.ppf(.95, late + 1, n - late)) if late < n else 1.,
            'probability_cushion_breach': float(np.mean(outcome['cushion_breach_days'] > 0))}


def historical_replay(rule, market, origin, past, settlement, bil):
    tape = market.loc[origin:].iloc[:rule['sessions'] + 1].copy()
    assert len(tape) == rule['sessions'] + 1 and tape.index[-1] <= pd.Timestamp(rule['development_end'])
    tape['BIL'] = bil.reindex(tape.index)
    cases = [*rule['cases'], 'BIL_zero'] if tape.BIL.notna().all() else rule['cases']
    rows, trace = [], []
    for name, mode, dynamic in product(cases, rule['modes'], (False, True)):
        ticker, interest = name.split('_')
        delay = 1 if mode == 'next_close' else 3
        gross = 1 + tape.cash_return.iloc[1:].to_numpy() if interest == 'rate' else np.ones(len(tape) - 1)
        quotes = tape[['SPY', ticker]].to_numpy()
        output = replay(quotes, gross, past, rule, dynamic=dynamic, delay=delay, settlement=settlement, trace=True)
        values = {label: origin if label == 'origin' else str(tape.index[-1].date()) for label in ('origin', 'end')}
        values.update(case=name, execution=mode, method='dynamic' if dynamic else 'fixed')
        rows.append({**values, **{key: value.item() for key, value in output.items() if key != 'trace'}})
        trace.append(output['trace'].assign(**values, date=tape.index))
        if name == 'SHY_zero' and dynamic:
            cut = 63
            altered = quotes.copy()
            altered[cut:, 0] *= .62
            other = replay(altered, gross, past, rule, dynamic=True, delay=delay, settlement=settlement, trace=True)
            pd.testing.assert_frame_equal(output['trace'].iloc[:cut], other['trace'].iloc[:cut], check_exact=True)
    return rows, trace


def simulate(rule, data, origin, past, settlement):
    rows, claims = [], {}
    past_only = data['dates'] <= origin
    cut = {key: value[past_only] if key in ('dates', 'levels', 'cash_gross') else value
           for key, value in data.items()}
    for law in ('all', 'crisis'):
        prices, markers = generator.draw_annual_windows(cut, origin, law, rule['annual_sample_count'], rule['seed'])
        check, matching = generator.draw_annual_windows(data, origin, law, 32, rule['seed'])
        comparable, prefix = generator.draw_annual_windows(cut, origin, law, 32, rule['seed'])
        np.testing.assert_array_equal(check, comparable)
        np.testing.assert_array_equal(matching['cash_gross'], prefix['cash_gross'])
        for name, mode, dynamic in product(rule['cases'], rule['modes'], (False, True)):
            ticker, interest = name.split('_')
            delay = 1 if mode == 'next_close' else 3
            quotes = prices[:, :, [0, 1 if ticker == 'SHY' else 2]]
            cash = markers['cash_gross'] if interest == 'rate' else np.ones(rule['sessions'])
            result = replay(quotes, cash, past, rule, dynamic=dynamic, delay=delay, settlement=settlement)
            rows.append(dict(origin=origin, law=law, case=name, execution=mode, method='dynamic' if dynamic else 'fixed',
                             **scenario_stats(result, rule)))
        claims[law] = generator.source_coverage(cut, origin)
        print(origin, law, flush=True)
    return rows, claims


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check:
        manifest = load_json(OUT / 'result.json')
        for item in (*manifest['inputs'], *manifest['outputs']):
            assert file_info(ROOT / item['path']) == item, item['path']
        print('PASS forensic inputs and outputs')
        return
    rule = load_json(PROTOCOL)
    market = assets.load()
    model, inputs = generator.load_joint_inputs(through=rule['development_end'])
    additional = OUT / 'bil_nav.csv'
    fund = pd.read_csv(additional, parse_dates=['date']).set_index('date', verify_integrity=True)
    bil = fund.nav_total_return_index
    inputs.extend(file_info(path) for path in (additional, OUT / 'bil_nav_receipt.json',
                  OUT / 'asset_receipt.json', ROOT / 'tools/s09/goals_bil_history.py'))
    rows, hist, tape, source_coverage = [], [], [], {}
    with threadpool_limits(limits=1):
        for origin in rule['origins']:
            past = market.loc[:origin, 'SPY'].tail(rule['reference_volatility_sessions'] + 1).to_numpy()
            assert len(past) == 253
            settlement = 3 if origin >= '2017-09-05' else 4
            evaluated, source_coverage[origin] = simulate(rule, model, origin, past, settlement)
            rows.extend(evaluated)
            observed, traces = historical_replay(rule, market, origin, past, settlement, bil)
            hist.extend(observed)
            tape.extend(traces)
    outputs = []
    for file, df in (('annual_var.csv', pd.DataFrame(rows)), ('observed.csv', pd.DataFrame(hist)),
                     ('observed_daily.csv', pd.concat(tape, ignore_index=True))):
        path = OUT / file
        df.to_csv(path, index=False, float_format='%.12g', lineterminator='\n')
        outputs.append(file_info(path))
    save_json(OUT / 'result.json', {
        'risk_rows': len(rows), 'observed_rows': len(hist), 'scope': 'Three pre-registered historical origins',
        'source_coverage': source_coverage, 'origin_prefix_checks': len(rule['origins']) * 2,
        'historical_future_quotes_checks': len(rule['origins']) * len(rule['modes']),
        'inputs': [*inputs, *(file_info(path) for path in (PROTOCOL, Path(__file__),
                   Path(assets.__file__), Path(generator.__file__)))], 'outputs': outputs})


if __name__ == '__main__':
    main()
