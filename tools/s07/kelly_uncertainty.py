"""Test one block-estimated mean ambiguity set on the common equity archive."""

from collections import defaultdict
from csv import DictReader
from pathlib import Path
import json

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, minimize
from threadpoolctl import threadpool_limits

from tools.s07 import defensive_trial as model
from tools.s07 import partial_rebalance as base


ROOT = base.ROOT
OUT = ROOT / 'research/studies/kelly_uncertainty'
AON = ROOT / 'research/stages/s04/evidence_r4/aon/analytical_check.json'


def shrink(x, rate):
    return (1 - rate) * x + rate * x.mean(axis=-1, keepdims=True)


def block_estimates(monthly_returns, settings):
    n = settings['monthly_return_blocks']
    m = settings['months_per_block']
    block = monthly_returns.reshape(n, m, monthly_returns.shape[1]).mean(axis=1)
    block = shrink(block, settings['mean_cross_section_shrink'])
    mean = block.mean(axis=0)
    return mean, (block - mean) / np.sqrt(n * (n - 1))


def solve(excess, fixed, ambiguity, method, settings):
    """Both objectives are concave; a linearization certifies global error."""
    n = excess.shape[1]
    cap = settings['equity_cap']
    individual = settings['issue_cap']
    eps = settings['numerical_smoothing']
    multiplier = settings['ambiguity_multiplier'] if method == 'uncertainty_kelly' else 0.0
    lower = fixed.min() + cap * min(0., float(excess.min()))
    lower -= multiplier * cap * np.linalg.norm(ambiguity, axis=0).max()
    assert lower > 0, 'No guaranteed positive gross on the declared feasible set'
    if method == 'markowitz':
        mean = excess.mean(axis=0)
        centered = excess - mean
        drift = fixed - fixed.mean()
        gamma = settings['gamma']

        def objective(w):
            volatility = drift + centered @ w
            return (-mean @ w + gamma / 2 * np.mean(volatility ** 2),
                    -mean + gamma * (centered.T @ volatility) / len(volatility))
    else:
        def objective(w):
            projection = ambiguity @ w
            radius = np.sqrt(eps ** 2 + projection @ projection)
            gross = fixed + excess @ w - multiplier * (radius - eps)
            assert np.all(gross > 0)
            shift_gradient = multiplier * (ambiguity.T @ projection) / radius
            return -np.log(gross).mean(), -(excess / gross[:, None]).mean(axis=0) + shift_gradient * (
                1 / gross).mean()

    upper = np.ones(n)
    solution = minimize(objective, np.full(n, cap / n), jac=True, method='SLSQP',
                        bounds=Bounds(0, individual), constraints=LinearConstraint(upper[None], 0, cap),
                        options={'ftol': 1e-13, 'maxiter': 400})
    w = np.clip(solution.x, 0, individual)
    assert np.isfinite(w).all() and w.sum() <= cap + 1e-9
    _, gradient = objective(w)
    cheapest = np.sort(gradient[gradient < 0])
    increments = np.clip(cap - individual * np.arange(len(cheapest)), 0, individual)
    gap = gradient @ w - cheapest @ increments
    assert -1e-9 <= gap < 2e-7, (method, gap, solution.message)
    return w, max(0., float(gap))


def get_targets(cfg, source, calendar, original, prices, nav, rates):
    frozen_result = base.s02.read_json(source.read(base.OUT / 'result.json'))
    path = source.read(base.OUT / 'targets.csv')
    assert base.s02.checksum(path) == frozen_result['output_sha256']['targets.csv']
    candidates = pd.read_csv(path, parse_dates=['signal'])
    overlay = base.s02.read_json(source.read(AON))
    boundary = pd.Timestamp(overlay['canceled_ex_date'])
    alias = overlay['only_apply_to_exact_archive_alias']
    close = prices.copy()
    close.loc[close.index < boundary, alias] *= overlay['before_ex_multiply_price_level_by']
    months = calendar.index[calendar.is_month_end]
    suspended = base.s02.read_json(source.read(base.OUT / 'terminal_status_protocol.json'))
    horizon = cfg['scenario_sessions']
    days_before = cfg['monthly_return_blocks'] * cfg['months_per_block'] + 1
    fund = cfg['fund_share']
    marks, reports, exported = {}, [], []
    with threadpool_limits(limits=1, user_api='blas'):
        for day, group in candidates.groupby('signal'):
            aliases, _ = original[day]
            ids = group.security_id.tolist()
            symbols = group.provider_ticker.tolist()
            assert len(ids) == len(set(ids)) == 40 and list(map(aliases.get, ids)) == symbols
            chosen = close if day >= boundary else prices
            if alias in symbols:
                assert ids[symbols.index(alias)] == overlay['security_id']
            sample = chosen.loc[:day, symbols].tail(253).to_numpy()
            assert len(sample) == 253
            month_ends = months[months < day][-days_before:]
            monthly = chosen.loc[month_ends, symbols].to_numpy()
            assert len(monthly) == days_before and np.isfinite(monthly).all() and np.isfinite(sample).all()
            mean, ambiguity = block_estimates(monthly[1:] / monthly[:-1] - 1, cfg)
            gross = sample[horizon:] / sample[:-horizon]
            gross *= (1 + mean) / gross.mean(axis=0)
            bonds = nav.loc[:day].tail(253).to_numpy()
            cash = rates.loc[:day].tail(253).to_numpy()
            assert len(bonds) == len(cash) == 253
            cash_gross = cash[horizon:] / cash[:-horizon]
            fixed = (1 - fund) * cash_gross + fund * bonds[horizon:] / bonds[:-horizon]
            excess = gross - cash_gross[:, None]
            solutions = {method: solve(excess, fixed, ambiguity, method, cfg)
                         for method in ('kelly', 'markowitz', 'uncertainty_kelly')}
            target = {method: result[0] for method, result in solutions.items()}
            nominal = target['kelly']
            robust = target['uncertainty_kelly']
            assert nominal.sum() > 0 and robust.sum() <= nominal.sum() + 1e-8
            target['matched_kelly'] = nominal * (robust.sum() / nominal.sum())
            target['half_kelly'] = nominal / 2
            target['equal'] = np.full(len(ids), cfg['equity_cap'] / len(ids))
            target['cash'] = np.zeros(len(ids))
            with_fund = {**aliases, 'FUND.IEF': 'IEF'}
            allocations = {}
            for method, weights in target.items():
                alloc = dict(zip(ids, weights))
                if str(day.date()) == suspended['signal']:
                    alloc.pop(suspended['security_id'], None)
                if method != 'cash':
                    alloc['FUND.IEF'] = fund
                allocations[method] = alloc
                exported.extend({'signal': day, 'method': method, 'security_id': key, 'weight': weight}
                                for key, weight in alloc.items() if weight > base.EPS)
            marks[day] = with_fund, allocations
            reports.append({'signal': str(day.date()), 'last_forecast_month': str(month_ends[-1].date()),
                            'joint_scenarios': len(excess),
                            'uncertainty_rank': int(np.linalg.matrix_rank(ambiguity, tol=1e-12)),
                            'ordinary_stock_weight': float(nominal.sum()),
                            'robust_stock_weight': float(robust.sum()),
                            'robust_haircut_bps': float(np.linalg.norm(ambiguity @ robust) * 10000),
                            'gaps': {method: result[1] for method, result in solutions.items()}})
    return close, marks, reports, exported


def summarize(cfg, close, sources, targets, events, rates, first, last, last_signal):
    results = {method: base.replay(cfg, close, sources, targets, events, start=first, end=last,
                                  last_signal=last_signal, method=method, fraction=1.)
               for method in cfg['methods']}
    common = min(result[0].day.iloc[-1] for result in results.values())
    outcomes, traces = {}, []
    for method, (ledger, decisions, stop, executed, _) in results.items():
        ledger = ledger.loc[ledger.day.le(common)].copy()
        unit = 0.
        fills = defaultdict(float)
        for fill in executed:
            if fill['provider_ticker'] == 'IEF':
                fills[fill['day']] += fill['executed_units']
        fund_weights = []
        for row in ledger.itertuples(index=False):
            unit += fills[row.day]
            fund_weights.append(unit * close.at[row.day, 'IEF'] / row.nav)
        ledger['equity_exposure'] = ledger.risky_weight - np.asarray(fund_weights)
        factors = ledger.day.map(rates) / rates.loc[first]
        for col in ('nav', 'cash', 'fee'):
            ledger[col] *= factors
        outcomes[method] = {**base.metrics(ledger, decisions.loc[decisions.day.lt(common)]),
                            'average_equity_exposure': ledger.equity_exposure.mean(), 'stop': stop}
        traces.append(ledger.assign(method=method))
    return {'start': str(first.date()), 'common_end': str(common.date()), 'complete': common == last,
            'results': outcomes}, traces


def main():
    source = base.s02.Inputs()
    cfg = base.s02.read_json(source.read(OUT / 'protocol.json'))
    cfg['defensive_funds'] = ['SHY', 'IEF']
    calendar, _, windows, closes, quote_sources = base.load_inputs(cfg, source)
    original, _, _ = model.read_targets(source, calendar, windows, cfg | {'methods': list(base.METHODS)})
    funded, sources, rates = model.attach_funds_and_rf(source, cfg, calendar, closes, quote_sources)
    packet = pd.read_csv(source.read(model.INPUT), parse_dates=['date'])
    nav = packet.loc[packet.ticker.eq('IEF')].set_index('date').nav_total_return_index
    # The cash index needs a full warmup before the first signal.
    rf = {}
    with source.read(base.s02.SESSION_FILE).open(encoding='utf-8-sig', newline='') as stream:
        for row in DictReader(stream):
            if row['date'] > cfg['last_session']:
                break
            rf[pd.Timestamp(row['date'])] = float(row['rf_fraction'])
    prior_cash = (1 + pd.Series(rf)).cumprod()
    corrected, targets, audits, weights = get_targets(cfg, source, calendar, original, closes, nav, prior_cash)
    funded.loc[:, corrected.columns] = corrected.loc[funded.index].div(rates, axis=0)
    events = base.unresolved_outcomes(source, cfg, calendar.index)
    start, end = funded.index[[0, -1]]
    dates = calendar.loc[start:end].query('is_month_end').index
    periods = {'full': (start, end, pd.Timestamp(cfg['last_signal']))}
    for year in cfg['fixed_annual_windows']:
        group = dates[dates.year == year]
        periods[str(year)] = (dates[dates < group[0]][-1], group[-1], group[-2])
    outcomes, traces = {}, []
    for label, limits in periods.items():
        outcomes[label], trace = summarize(cfg, funded, sources, targets, events, rates, *limits)
        traces.extend(month.assign(period=label) for month in trace)
        print(label, outcomes[label]['common_end'], flush=True)
    daily = OUT / 'daily.csv'
    target_file = OUT / 'weights.csv'
    pd.concat(traces, ignore_index=True).to_csv(daily, index=False, float_format='%.12g')
    pd.DataFrame(weights).to_csv(target_file, index=False, float_format='%.12g')
    payload = {'protocol': cfg['id'], 'signals': audits, 'periods': outcomes, 'input_sha256': source.receipts,
               'output_sha256': {p.name: base.s02.checksum(p) for p in (daily, target_file)},
               'code_sha256': {Path(f).relative_to(ROOT).as_posix(): base.s02.checksum(Path(f))
                               for f in (__file__, base.__file__, model.__file__)},
               'reserved_outcomes_used': False}
    (OUT / 'result.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
