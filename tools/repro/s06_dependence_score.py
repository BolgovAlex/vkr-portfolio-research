"""Score the frozen S06 joint forecasts and check sensitivity to one common shock."""

from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s06_risk_comparison import joint_forecasts
from tools.s06_scenarios import (load_frozen_inputs, recenter_returns, severe_joint_decline,
                                 weighted_crps)
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s06/scenarios/dependence_score'
PROTOCOL = OUT / 'protocol.json'
RISK = ROOT / 'research/studies/scenario_risk_comparison/protocol.json'
BASE_SCORES = RISK.with_name('scores.csv')
BENCHMARK = ROOT / 'data/release_v1/market_inputs/benchmark_daily.csv'


def variogram(scenarios, realized, scales):
    first, second = np.triu_indices(len(realized), k=1)
    standardized = scenarios / scales
    observed = realized / scales
    target = np.sqrt(np.abs(observed[first] - observed[second]))
    error = 0.0
    for begin in range(0, len(first), 2048):
        group = slice(begin, begin + 2048)
        pairs = np.sqrt(np.abs(standardized[:, first[group]] - standardized[:, second[group]]))
        error += np.square(pairs.mean(axis=0) - target[group]).sum()
    return float(error / len(first))


def check_formula():
    joint = np.array([[0., 0.], [1., 1.]])
    opposite = np.array([[0., 1.], [1., 0.]])
    observation = np.zeros(2)
    np.testing.assert_array_equal(joint.mean(axis=0), opposite.mean(axis=0))
    assert variogram(joint, observation, np.ones(2)) == 0
    assert variogram(opposite, observation, np.ones(2)) == 1
    np.testing.assert_allclose(variogram(opposite, observation, np.full(2, 2.)), .5)


def bootstrap(differences, config, width):
    count = len(differences)
    rng = np.random.default_rng(config['seed'])
    draws = config['bootstrap_draws']
    starts = rng.integers(count, size=(draws, (count + width - 1) // width, 1))
    indices = ((starts + np.arange(width)) % count).reshape(draws, -1)[:, :count]
    selected = differences[indices]
    denominators = np.isfinite(selected).sum(axis=1)
    keep = denominators > 0
    estimates = np.nansum(selected[keep], axis=1) / denominators[keep]
    return {'block_months': width, 'nonempty_draws': int(keep.sum()),
            'percentile_interval_95': np.quantile(estimates, [.025, .975]).tolist()}


def tail_forecast(samples, weights, observed):
    order = np.argsort(samples, kind='stable')
    index = np.searchsorted(np.cumsum(weights[order]), .05)
    quantile = float(samples[order[index]])
    return quantile, bool(observed < quantile)


def shock_diagnostic(history, dates, spy, raw, weights, rule):
    increments = np.diff(np.log(history), axis=0)
    worst = int(np.argmin(increments.mean(axis=1)))
    starts = np.arange(rule['initial_scale_sessions'], len(history) - rule['horizon_sessions'])
    touched = (starts <= worst) & (worst < starts + rule['horizon_sessions'])
    assert len(starts) == len(weights) and touched.any() and not touched.all()
    new_weights = weights[~touched] / weights[~touched].sum()
    target = weights @ raw
    kept = recenter_returns(raw[~touched], new_weights, target)
    np.testing.assert_allclose(new_weights @ kept, target, atol=1e-12, rtol=0)

    def moments(values, probabilities):
        basket = values.mean(axis=1)
        mean = probabilities @ basket
        return {'joint_decline_probability': float(probabilities @ severe_joint_decline(values)),
                'basket_mean_return': float(mean),
                'basket_standard_deviation': float(np.sqrt(probabilities @ np.square(basket - mean)))}

    return {'date': str(dates[worst + 1].date()),
            'mean_daily_log_return_on_signal_roster': float(increments[worst].mean()),
            'negative_issue_fraction': float((increments[worst] < 0).mean()),
            'spy_adjusted_return': float(spy.loc[dates[worst + 1]] / spy.loc[dates[worst]] - 1),
            'all_original_blocks': len(raw), 'blocks_containing_shock': int(touched.sum()),
            'remaining_blocks': len(kept), 'original': moments(raw, weights),
            'after_omission_before_recentering': moments(raw[~touched], new_weights),
            'after_omission_with_fixed_means': moments(kept, new_weights)}


def collect(config, rule, calendar, roster, prices, spy):
    horizon, width = rule['horizon_sessions'], rule['historical_closes']
    start, stop = map(pd.Timestamp, rule['forecast_period'])
    rows, shock = [], None
    for signal, group in roster.loc[roster.signal_date.between(start, stop)].groupby('signal_date'):
        pos = calendar.index.get_loc(signal)
        begin = pos - width + 1
        assert begin >= 0
        past = calendar.iloc[begin:pos + 1]
        assert past.daily_bar_available_at_utc.le(calendar.at[signal, 'signal_at_utc']).all()
        history = prices[group.provider_ticker].iloc[begin:pos + 1].to_numpy()
        assert np.isfinite(history).all() and (history > 0).all()
        benchmark_history = spy.reindex(past.index[-252:]).to_numpy()
        assert len(benchmark_history) == 252 and np.isfinite(benchmark_history).all()
        assert (benchmark_history > 0).all()
        drawdown = 1 - benchmark_history[-1] / benchmark_history.max()
        day = signal.date().isoformat()
        row = {'signal_date': day, 'securities': len(group), 'spy_drawdown': float(drawdown),
               'regime': 'spy_drawdown_at_least_10pct' if drawdown >= .10 else 'spy_drawdown_below_10pct'}
        future = prices[group.provider_ticker].iloc[pos + 1:pos + horizon + 1].to_numpy()
        if len(future) < horizon:
            rows.append({**row, 'status': 'censored', 'observed_securities': None, 'observed_pairs': None})
            continue
        raw, filtered, weights = joint_forecasts(history, rule)
        np.testing.assert_allclose(weights @ raw, weights @ filtered, rtol=0, atol=1e-12)
        assert np.all(weights == 1 / len(weights))
        if day == config['shock_diagnostic']['signal']:
            shock = shock_diagnostic(history, past.index, spy, raw, weights, rule)
        observed = np.isfinite(future).all(axis=0)
        count = int(observed.sum())
        full = count == len(group)
        status = 'observed' if full else 'future_prices_incomplete'
        assert count >= 2
        response = future[-1, observed] / history[-1, observed] - 1
        scales = np.std(np.diff(np.log(history), axis=0), axis=0, ddof=1) * np.sqrt(horizon)
        scales = np.maximum(scales[observed], 1e-8)
        row.update(status=status, blocks=len(weights), observed_securities=count,
                   observed_pairs=count * (count - 1) // 2,
                   raw_variogram=variogram(raw[:, observed], response, scales),
                   filtered_variogram=variogram(filtered[:, observed], response, scales))
        if full:
            basket = response.mean()
            event = int(severe_joint_decline(response))
            for name, values in (('raw', raw), ('filtered', filtered)):
                samples = values.mean(axis=1)
                q, breach = tail_forecast(samples, weights, basket)
                row.update({f'{name}_crps': weighted_crps(samples, weights, basket),
                            f'{name}_brier': float((weights @ severe_joint_decline(values) - event)**2),
                            f'{name}_quantile_5': q, f'{name}_below_quantile_5': breach})
        rows.append(row)
    assert shock is not None
    return rows, shock


def compare_with_frozen_scores(rows):
    evaluation = pd.DataFrame(rows)
    original = pd.read_csv(BASE_SCORES, dtype={'signal_date': str})
    columns = ['signal_date', 'securities', 'status']
    pd.testing.assert_frame_equal(evaluation[columns], original[columns])
    observed = evaluation.status.eq('observed')
    for metric in ('raw_crps', 'filtered_crps', 'raw_brier', 'filtered_brier'):
        np.testing.assert_allclose(evaluation.loc[observed, metric], original.loc[observed, metric],
                                   rtol=1e-9, atol=1e-12)
    return evaluation


def summarize(rows, config):
    scores = compare_with_frozen_scores(rows)
    observed = scores.status.eq('observed')
    delta = scores.filtered_variogram - scores.raw_variogram
    primary_values = delta.where(observed).to_numpy()
    widths = [config['primary_calendar_block'], *config['sensitivity_calendar_blocks']]
    primary = [bootstrap(primary_values, config, width) for width in widths]
    differences = {name: float((scores.loc[observed, 'filtered_' + name] -
                                scores.loc[observed, 'raw_' + name]).mean()) for name in ('crps', 'brier')}
    regimes = {}
    for name, subset in scores.loc[observed].groupby('regime', sort=True):
        regimes[name] = {'dates': len(subset), 'mean_variogram_delta': float(delta.loc[subset.index].mean()),
                         **{f'{law}_below_5pct_quantile': int(subset[law + '_below_quantile_5'].sum())
                            for law in ('raw', 'filtered')}}
    pair_coverage = scores.observed_pairs / (scores.securities * (scores.securities - 1) / 2)
    return {'statuses': {k: int(v) for k, v in scores.status.value_counts().items()},
            'full_dates': {'dates': int(observed.sum()),
                           'raw_mean_variogram': float(scores.loc[observed, 'raw_variogram'].mean()),
                           'filtered_mean_variogram': float(scores.loc[observed, 'filtered_variogram'].mean()),
                           'mean_delta': float(np.nanmean(primary_values)), 'paired_bootstrap': primary,
                           'guardrail_differences_filtered_minus_raw': differences,
                           'regimes': regimes,
                           **{f'{law}_below_5pct_quantile': int(scores.loc[observed, law + '_below_quantile_5'].sum())
                              for law in ('raw', 'filtered')}},
            'observed_pair_sensitivity': {'dates': int(delta.notna().sum()),
                                          'mean_pair_coverage': float(pair_coverage.mean()),
                                          'min_pair_coverage': float(pair_coverage.min()),
                                          'mean_delta': float(delta.mean()),
                                          'paired_bootstrap': bootstrap(delta.to_numpy(), config, widths[0])},
            'promote_filter': bool(primary[0]['percentile_interval_95'][1] < 0
                                   and max(differences.values()) <= 0)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check == (args.output is not None):
        parser.error('Укажите --check или --output')
    check_formula()
    config = load_json(PROTOCOL)
    rule = load_json(RISK)
    current_inputs = [file_info(path) for path in (RISK, BASE_SCORES, BENCHMARK)]
    assert {v['path']: v['sha256'] for v in current_inputs} == config['input_sha256']
    base = ROOT / rule['input_protocol']
    cal, roster, prices, inputs = load_frozen_inputs(load_json(base))
    spy = pd.read_csv(BENCHMARK, usecols=['date', 'adjusted_close'], parse_dates=['date']).set_index('date')
    assert spy.index.is_unique and spy.index.is_monotonic_increasing
    rows, shock = collect(config, rule, cal, roster, prices, spy.adjusted_close)
    code = (Path(__file__).resolve(), ROOT / 'tools/s06_risk_comparison.py', ROOT / 'tools/s06_scenarios.py')
    result = {'study': config['id'], 'inputs': [*inputs, *current_inputs, file_info(PROTOCOL), file_info(base)],
              'code': [file_info(path) for path in code], 'summary': summarize(rows, config),
              'shock_diagnostic': shock, 'rows': rows}
    if args.check:
        assert result == load_json(OUT / 'result.json')
    else:
        save_json(args.output, result)
    print(result['summary'], result['shock_diagnostic'])


if __name__ == '__main__':
    main()
