"""Run fixed-cohort stock portfolio scenarios at the 2019 year-end signal."""

import argparse
from csv import DictReader
from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
from itertools import product
import json
from math import ceil
from pathlib import Path
import platform

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
import pandas as pd
import scipy
from scipy.stats import binomtest
from threadpoolctl import threadpool_limits

from tools.s08 import risk
from tools.s09 import dynamic_cushion
from tools.s09 import dynamic_cushion_stocks as stocks
from tools.s09 import goals_policy
from tools.s09 import goals_cushion_paths as joint
from tools.s09 import joint_stress
from tools.s09 import s09_annual_batch as engine
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = stocks.OUT / 'annual_risk'
PROTOCOL = OUT / 'protocol.json'
DAILY = stocks.ADMISSIONS.parent.parent / 's02_daily'
ROSTER = stocks.OUT / 'fortive/coverage.csv'
METHODS = ('fixed', 'dynamic', 'dynamic_ceiling')
MEASURES = ('terminal_loss', 'terminal_goal_shortfall', 'paid', 'paid_on_time', 'ever_late',
            'max_close_loss', 'max_flow_adjusted_drawdown', 'fees', 'turnover')


def covered_levels(settings, policy):
    """Use only windows published for the same identity through the origin signal."""
    origin = pd.Timestamp(settings['origin'])
    with ROSTER.open(encoding='utf-8', newline='') as source:
        selected = []
        for row in DictReader(source):
            if row['signal_date'] > settings['origin']:
                break
            if row['signal_date'] == settings['origin'] and row['basket'] == 'all_fractional':
                selected.append(row)
    roster, = selected
    assert roster['signal_date'] == roster['membership_date'] == policy['origin']
    names = roster['security_ids'].split('|')
    assert names == sorted(set(names)) and len(names) == int(roster['selected'])
    origin_candidates = int(roster['s02_s04_rows'])
    admission = pd.read_parquet(stocks.ADMISSIONS, filters=[('signal_date', '==', origin)])
    admission = admission.set_index('security_id', verify_integrity=True).loc[names]
    tickers = admission.provider_ticker.tolist()
    assert len(set(tickers)) == len(names) and admission.signal_at_utc.nunique() == 1
    signal = admission.signal_at_utc.iat[0]
    for field in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'):
        assert admission[field].le(signal).all()
    anchor = admission.oldest_anchor.max()

    daily_manifest = DAILY / 'manifest.json'
    bars_path = DAILY / 'development_warmup_closes.parquet'
    windows_path = DAILY / 'development_signal_windows.parquet'
    daily_files = [file_info(path) for path in (bars_path, windows_path)]
    assert daily_files == load_json(daily_manifest)['outputs']
    windows = pd.read_parquet(windows_path, filters=[
        ('signal_date', '<=', origin), ('signal_date', '>=', anchor), ('security_id', 'in', names)])
    windows = windows.loc[windows.provider_ticker.eq(windows.security_id.map(admission.provider_ticker))]
    us, joint_files = joint.load_joint_inputs(through=settings['origin'])
    calendar = pd.DatetimeIndex(us['dates'])
    dates = calendar[calendar >= anchor]
    eligible_rows = np.zeros((len(dates), len(names)), dtype=bool)
    columns = {key: i for i, key in enumerate(names)}
    for row in windows.itertuples(index=False):
        left = dates.searchsorted(row.first_session, side='left')
        right = dates.searchsorted(row.signal_date, side='right')
        eligible_rows[left:right, columns[row.security_id]] = True

    bars = pd.read_parquet(bars_path, filters=[
        ('session_date', '<=', origin), ('session_date', '>=', anchor),
        ('provider_ticker', 'in', tickers), ('assumed_available_at_utc', '<=', signal)])
    assert bars.assumed_available_at_utc.le(signal).all()
    level = bars.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
    matrix = level.reindex(index=dates, columns=tickers).to_numpy()
    present = (np.isfinite(matrix) & (matrix > 0) & eligible_rows).all(axis=1)
    start = np.flatnonzero(~present)[-1] + 1 if not present.all() else 0
    assert start < len(dates) - 1
    dates = dates[start:]
    sources = bars.loc[bars.session_date.isin(dates)].pivot(
        index='session_date', columns='provider_ticker', values='source').reindex(index=dates, columns=tickers)
    assert sources.notna().all().all() and sources.nunique().eq(1).all()
    assert dates[-1] == origin and dates[0] >= anchor
    spy_shy = us['levels'][calendar.get_indexer(dates), :2]
    levels = np.column_stack([matrix[start:], spy_shy[:, 1], spy_shy[:, 0]])
    n = policy['reference_volatility_sessions']
    history = np.diff(np.log(us['levels'][-(n + 1):, 0]))
    assert len(history) == n

    coverage = {
        'origin_signal_at_utc': signal.isoformat(),
        'origin_candidate_count': origin_candidates,
        'securities': len(names),
        'security_ids': names,
        'latest_identity_anchor': anchor.date().isoformat(),
        'first_common_close': dates[0].date().isoformat(),
        'last_common_close': dates[-1].date().isoformat(),
        'return_sessions': len(levels) - 1,
        'source_names': sorted(sources.stack().unique().tolist()),
        'worst_spy_source_drawdown': float((1 - spy_shy[:, 0] / np.maximum.accumulate(spy_shy[:, 0])).max()),
    }
    files = [file_info(ROSTER), file_info(stocks.ADMISSIONS), *daily_files,
             file_info(daily_manifest), *joint_files]
    return names, dates, levels, history, coverage, files


def draw_prices(levels, starts, width):
    """All assets, including SPY, share the same within-block day indices."""
    ending = starts[..., None] + np.arange(1, width + 1)
    gross = (levels[ending] / levels[ending - 1]).reshape(len(starts), -1, levels.shape[-1])
    prices = np.ones((len(gross), gross.shape[1] + 1, levels.shape[-1]))
    np.cumprod(gross, axis=1, out=prices[:, 1:])
    target = levels[starts + width] / levels[starts]
    np.testing.assert_allclose(prices[:, width::width] / prices[:, :-1:width], target,
                               atol=2e-12, rtol=2e-12)
    return prices


def volatility(prices, history, window):
    implied = np.diff(np.log(prices[..., -1]), axis=1)
    trailing = np.broadcast_to(history[-window:], (len(prices), window))
    combined = np.hstack([trailing, implied])
    values = sliding_window_view(combined, window, axis=1).std(axis=-1, ddof=1)
    values[:, 0] = history.std(ddof=1)
    return values


def method_rule(policy, settings, method):
    if method != 'dynamic_ceiling':
        return policy
    ceiling = settings['stress_variant']['equity_ceiling']
    return {**policy, 'equity_max_multiplier': ceiling / policy['equity_reference_weight']}


def batch(prices, vols, history, settlement, policy, settings, lag, method, trace=False):
    return engine.replay(
        prices[..., :-1], vols, history.std(ddof=1), settlement,
        method_rule(policy, settings, method), delay=lag, dynamic=method != 'fixed', trace=trace,
    )


def scalar_market(prices, vol, names, policy, settlement, reference):
    instruments = [*names, stocks.FUND]
    marks = len(prices)
    first = pd.Timestamp(policy['origin']).date()
    dates = tuple(first + timedelta(days=i) for i in range(marks))
    quotes = {day: dict(zip(instruments, row[:-1], strict=True)) for day, row in zip(dates, prices, strict=True)}
    rosters = {day: (dates[0], len(names), {'all_fractional': names})
               for day in dates[:-1:policy['trade_spacing']]}
    releases = {day: day + timedelta(days=int(lag)) for day, lag in zip(dates, settlement, strict=True)}
    sale_lags = dict(zip(dates, settlement, strict=True))
    volume = {(day, key) for day in dates for key in instruments}
    return stocks.Market(dates, quotes, dict.fromkeys(dates, {}), volume, set(), releases, sale_lags,
                         {}, vol, reference, rosters)


def crosscheck(prices, history, names, settlement, policy, settings):
    """Compare actual path timing and ledger against the existing scalar S09 implementation."""
    fields = ('nav', 'cash', 'equity', 'shy', 'paid', 'paid_on_time', 'arrears', 'unsettled_sales',
              'fees', 'turnover', 'reserve', 'equity_fraction', 'unit_nav')
    vols = volatility(prices, history, policy['volatility_window'])
    error = 0.
    scalar_error = []
    for lag, method in product(policy['delay_sessions'], METHODS):
        out = batch(prices, vols, history, settlement, policy, settings, lag, method, trace=True)
        assert out['completed'].all()
        rule = method_rule(policy, settings, method)
        for i, path in enumerate(prices):
            market = scalar_market(path, vols[i], names, policy, settlement, history.std(ddof=1))
            result = stocks.replay(market, rule, 'all_fractional', lag, 'confirmed_volume', method != 'fixed')
            daily, orders, fills, _, stopped = result
            assert stopped is None
            scalar_error.append(stocks.reconcile(market, rule, lag, 'confirmed_volume', result))
            for name in fields:
                expected, actual = daily[name].to_numpy(), out['daily']['allocation' if name == 'equity_fraction' else name][i]
                np.testing.assert_allclose(expected, actual, atol=2e-7, rtol=2e-12)
                error = max(error, float(np.max(np.abs(expected - actual))))
            date_index = {day: index for index, day in enumerate(market.dates)}
            key_index = {key: index for index, key in enumerate([*names, stocks.FUND])}
            expected = np.zeros_like(prices[i, :, :-1])
            limits = np.zeros_like(expected)
            for signal, _, key, qty, limit in orders:
                index = date_index[signal], key_index[key]
                expected[index], limits[index] = qty, limit
            np.testing.assert_allclose(expected, out['daily']['submitted'][i], atol=2e-7, rtol=2e-12)
            np.testing.assert_allclose(limits, out['daily']['submitted_limit'][i], atol=2e-7, rtol=2e-12)
            expected.fill(0.)
            for _, fill, key, qty, _, _ in fills:
                expected[date_index[fill], key_index[key]] = qty
            np.testing.assert_allclose(expected, out['daily']['fills'][i], atol=2e-7, rtol=2e-12)

    changed = prices[[0]].copy()
    mutation_day = 64
    changed[:, mutation_day:, :] *= 1.17
    changed_vol = volatility(changed, history, policy['volatility_window'])
    np.testing.assert_array_equal(vols[[0], :mutation_day], changed_vol[:, :mutation_day])
    for lag, method in product(policy['delay_sessions'], METHODS):
        before = batch(prices[[0]], vols[[0]], history, settlement, policy, settings, lag, method, trace=True)
        after = batch(changed, changed_vol, history, settlement, policy, settings, lag, method, trace=True)
        for key, values in before['daily'].items():
            np.testing.assert_array_equal(values[:, :mutation_day], after['daily'][key][:, :mutation_day])
        assert before['terminal_loss'].item() != after['terminal_loss'].item()
    return {'scalar_comparisons': len(prices) * len(policy['delay_sessions']) * len(METHODS),
            'max_daily_numeric_difference': error, 'max_independent_ledger_residual': max(scalar_error),
            'future_mutation_day': mutation_day, 'unchanged_prefix_sessions': mutation_day}


def usd(value):
    return round(float(value), 6)


def summary(rows, settings, policy, sampled):
    loss = rows['terminal_loss']
    alpha, confidence = settings['risk_alpha'], settings['confidence']
    adverse = int((loss > policy['annual_loss_limit_usd']).sum())
    out = {
        'paths': len(loss),
        'var99_usd': usd(risk.empirical_var(loss, alpha)),
        'es99_usd': usd(risk.expected_shortfall(loss, alpha)),
        'terminal_limit_exceedance_count': adverse,
        'max_terminal_loss_usd': usd(loss.max()),
        'intrayear_floor_touch_count': int((rows['max_close_loss'] >= policy['annual_loss_limit_usd']).sum()),
        'late_payment_path_count': int(rows['ever_late'].sum()),
        'median_loss_usd': usd(np.median(loss)),
        'median_shortfall_usd': usd(np.median(rows['terminal_goal_shortfall'])),
        'median_drawdown_pct': usd(100 * np.median(rows['max_flow_adjusted_drawdown'])),
        'worst_drawdown_pct': usd(100 * rows['max_flow_adjusted_drawdown'].max()),
        'mean_fees_usd': usd(rows['fees'].mean()),
        'min_paid_on_time_usd': usd(rows['paid_on_time'].min()),
    }
    if sampled:
        bounds = risk.quantile_bounds(loss, alpha, confidence)
        interval = binomtest(adverse, len(loss)).proportion_ci(confidence)
        out.update(var99_mc_bounds_usd={key: usd(value) for key, value in asdict(bounds).items()},
                   model_exceedance_mc_interval=[float(interval.low), float(interval.high)])
    return out


def bootstrap_tail(losses, indices, alpha):
    """Compute quantile and fractional tail on the same resampled path rows."""
    count = len(losses)
    rank = ceil(count * alpha)
    boot = np.sort(losses[indices], axis=1)
    var = boot[:, rank - 1]
    mass = count * (1 - alpha)
    es = (boot[:, rank:].sum(axis=1) + (mass - (count - rank)) * var) / mass
    return np.stack([var, es], axis=-1)


def interval(values, confidence):
    tail = (1 - confidence) / 2
    return [usd(x) for x in np.quantile(values, [tail, 1 - tail])]


def scenario_results(starts, width, levels, history, settlement, policy, settings):
    values = {(lag, method): {key: [] for key in MEASURES}
              for lag, method in product(policy['delay_sessions'], METHODS)}
    chunk = settings['path_batch_size']
    for i in range(0, len(starts), chunk):
        prices = draw_prices(levels, starts[i:i + chunk], width)
        vols = volatility(prices, history, policy['volatility_window'])
        for (lag, method), collection in values.items():
            out = batch(prices, vols, history, settlement, policy, settings, lag, method)
            if not out['completed'].all():
                raise RuntimeError(f"Stopped draws at width {width}, batch {i}: {out['stop_reason'][~out['completed']]}")
            for key, arrays in collection.items():
                arrays.append(out[key])
    return {key: {measure: np.concatenate(arrays) for measure, arrays in group.items()}
            for key, group in values.items()}


def summarize_law(rows, settings, policy, sampled, width):
    count = len(next(iter(rows.values()))['terminal_loss'])
    sizes = settings['paths_per_seed']
    confidence = settings['confidence']
    if sampled:
        rng = np.random.default_rng(settings['bootstrap_seed'] + width)
        indices = rng.integers(count, size=(settings['bootstrap_count'], count))
    report = {}
    for lag in policy['delay_sessions']:
        by_method, boot = {}, {}
        for method in METHODS:
            measures = rows[lag, method]
            entry = summary(measures, settings, policy, sampled)
            if sampled:
                loss = measures['terminal_loss']
                boot[method] = bootstrap_tail(loss, indices, settings['risk_alpha'])
                entry['es99_mc_bootstrap_interval_usd'] = interval(boot[method][:, 1], confidence)
                entry['separate_seed_var99_usd'] = [
                    usd(risk.empirical_var(loss[i:i + sizes], settings['risk_alpha']))
                    for i in range(0, count, sizes)]
            by_method[method] = entry
        pairs = {}
        for left, right in (('fixed', 'dynamic'), ('dynamic', 'dynamic_ceiling')):
            before, after = by_method[left], by_method[right]
            delta = rows[lag, right]['terminal_loss'] - rows[lag, left]['terminal_loss']
            pair = {
                'delta_var99_usd': usd(after['var99_usd'] - before['var99_usd']),
                'delta_es99_usd': usd(after['es99_usd'] - before['es99_usd']),
                'mean_paired_delta_loss_usd': usd(delta.mean()),
                'paths_with_lower_loss': int((delta < -1e-7).sum()),
            }
            if sampled:
                difference = boot[right] - boot[left]
                pair.update(delta_var99_mc_bootstrap_interval_usd=interval(difference[:, 0], confidence),
                            delta_es99_mc_bootstrap_interval_usd=interval(difference[:, 1], confidence))
            pairs[f'{right}_minus_{left}'] = pair
        report[str(lag)] = {'policies': by_method, 'paired': pairs}
    return report


def stress_cases(settings, policy, stock_count):
    protocol = load_json(ROOT / settings['stress_protocol'])
    allowed = settings['stress_cases']
    results = [joint_stress.stress_prices(row, policy['sessions'])
               for row in protocol['scenarios'] if row['id'] in allowed]
    names = [row['id'] for row in protocol['scenarios'] if row['id'] in allowed]
    common = np.stack(results)
    return names, np.concatenate([np.repeat(common[..., :1], stock_count, axis=2),
                                  common[..., 1:], common[..., :1]], axis=2)


def stress_report(prices, names, history, settlement, settings, policy):
    vols = volatility(prices, history, policy['volatility_window'])
    report = {case: {} for case in names}
    for lag, method in product(policy['delay_sessions'], METHODS):
        out = batch(prices, vols, history, settlement, policy, settings, lag, method, trace=True)
        assert out['completed'].all()
        for i, case in enumerate(names):
            data = out['daily']
            row = {key: usd(out[key][i]) for key in MEASURES if key != 'ever_late'}
            if case == 'joint_two_gaps':
                equities, fund = data['equity'][i, 63], data['shy'][i, 63]
                row['preshock_equity_usd'], row['preshock_shy_usd'] = usd(equities), usd(fund)
                row['unchanged_holding_shock_usd'] = usd(.50 * equities + .15 * fund)
                row['stock_sell_orders_from_first_gap'] = int((data['submitted'][i, 64, :-1] < 0).sum())
                row['stock_sell_fills_on_second_gap'] = int((data['fills'][i, 65, :-1] < 0).sum())
            report[case].setdefault(str(lag), {})[method] = row
    return report


def run():
    settings = load_json(PROTOCOL)
    policy = load_json(ROOT / settings['policy'])
    names, dates, levels, history, coverage, files = covered_levels(settings, policy)
    n = policy['sessions']
    settlement = np.full(n + 1, settings['settlement_sessions'])
    stress_names, stress_paths = stress_cases(settings, policy, len(names))
    longest = settings['block_lengths'][-1]
    history_sample = draw_prices(levels, np.array([[0], [len(levels) - n - 1]]), longest)
    crosschecks = crosscheck(np.concatenate([history_sample, stress_paths]), history, names,
                             settlement, policy, settings)
    laws = {}
    for width, minimum in zip(settings['block_lengths'], settings['min_disjoint_source_blocks'], strict=True):
        support = len(levels) - width
        if n % width or (len(levels) - 1) // width < minimum:
            raise ValueError(f'Insufficient disjoint blocks of {width} sessions')
        sampled = width < n
        if sampled:
            starts = np.concatenate([
                np.random.default_rng(seed).integers(support, size=(settings['paths_per_seed'], n // width))
                for seed in settings['sampling_seeds']
            ])
        else:
            starts = np.arange(support)[:, None]
        assert (starts >= 0).all() and (starts + width < len(dates)).all()
        rows = scenario_results(starts, width, levels, history, settlement, policy, settings)
        laws[str(width)] = {
            'source_windows': support,
            'disjoint_source_blocks': (len(levels) - 1) // width,
            'sampled_distinct_source_windows': int(np.unique(starts).size),
            'latest_sampled_close': dates[starts.max() + width].date().isoformat(),
            'draw_index_sha256': sha256(starts.astype('<i8').tobytes()).hexdigest(),
            'iid_draws_conditional_on_law': sampled,
            'results': summarize_law(rows, settings, policy, sampled, width),
        }
        print(f'Completed {width}-session source law, {len(starts)} paired paths', flush=True)

    records = files + [file_info(path) for path in (
        PROTOCOL, ROOT / settings['policy'], ROOT / settings['stress_protocol'],
        Path(__file__), Path(engine.__file__), Path(stocks.__file__),
        Path(dynamic_cushion.__file__), Path(goals_policy.__file__),
        Path(joint_stress.__file__), Path(risk.__file__))]
    return {
        'protocol': settings['id'],
        'coverage': coverage,
        'reference_spy_log_volatility': float(history.std(ddof=1)),
        'ledger_check': crosschecks,
        'laws': laws,
        'designed_stress': stress_report(stress_paths, stress_names, history, settlement, settings, policy),
        'receipts': list({row['path']: row for row in records}.values()),
        'runtime': {'python': platform.python_version(), 'numpy': np.__version__, 'pandas': pd.__version__,
                    'scipy': scipy.__version__},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--output', type=Path)
    group.add_argument('--check', type=Path)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = json.dumps(run(), indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.write_text(result, encoding='utf-8')
    else:
        if args.check.read_text(encoding='utf-8') != result:
            parser.exit(1, 'Annual scenario result differs from the saved JSON.\n')
        print('PASS: exact broad annual scenario JSON')


if __name__ == '__main__':
    main()
