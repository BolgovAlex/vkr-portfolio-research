"""Replay two joint historical scenario laws using development data through 2021."""

from pathlib import Path

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s06/scenarios'
PROTOCOL = OUT / 'protocol.json'
S02 = ROOT / 'research/stage_close/s02'
ARCHIVE = ROOT / '.research_work/long_history/prices/johnbrick_prices.parquet'
NONTRADE = ROOT / '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
HISTORIC_ROSTER = S02 / 'local/eligibility.parquet'


def load_frozen_inputs(protocol):
    manifest = load_json(S02 / 'build_manifest.json')
    expected = {**manifest['input_hashes'], **manifest['outputs']}
    files = [file_info(path) for path in (CALENDAR, HISTORIC_ROSTER, ARCHIVE, NONTRADE)]
    assert all(item['sha256'] == expected[item['path']] for item in files)
    start = pd.Timestamp(protocol['signals_start'])
    archive_from = pd.Timestamp(protocol['price_archive_read_from'])
    end = pd.Timestamp(protocol['development_end'])

    calendar = pd.read_csv(CALENDAR, usecols=['date', 'is_month_end', 'daily_bar_available_at_utc', 'signal_at_utc'],
                           parse_dates=['date']).set_index('date').loc[archive_from:end]
    for column in ['daily_bar_available_at_utc', 'signal_at_utc']:
        calendar[column] = pd.to_datetime(calendar[column], utc=True, format='mixed')
    roster = pd.read_parquet(HISTORIC_ROSTER, columns=['signal_date', 'security_id', 'provider_ticker', 'analytical_eligible'],
                             filters=[('signal_date', '>=', start), ('signal_date', '<=', end)])
    roster = roster.loc[roster.analytical_eligible].sort_values(['signal_date', 'security_id'])
    assert not roster.duplicated(['signal_date', 'security_id']).any()
    assert not roster.duplicated(['signal_date', 'provider_ticker']).any()

    filters = [('date', '>=', archive_from), ('date', '<=', end)]
    prices = pd.read_parquet(ARCHIVE, columns=['date', 'ticker', 'close', 'adj_close', 'source'], filters=filters)
    assert prices.date.max() <= end
    prices = prices.loc[prices.ticker.isin(roster.provider_ticker.unique()) & prices.date.isin(calendar.index)]
    known_sources = load_json(S02 / 'protocol.json')['candidate_price_sources']
    prices = prices.loc[prices.source.isin(known_sources) & np.isfinite(prices.close) & prices.close.gt(0)
                        & np.isfinite(prices.adj_close) & prices.adj_close.gt(0)]
    halted = pd.read_csv(NONTRADE, usecols=['ticker', 'date'], parse_dates=['date']).drop_duplicates()
    halted_index = pd.MultiIndex.from_frame(halted[['date', 'ticker']])
    price_index = pd.MultiIndex.from_frame(prices[['date', 'ticker']])
    prices = prices.loc[~price_index.isin(halted_index)]
    assert not prices.duplicated(['date', 'ticker']).any()
    matrix = prices.pivot(index='date', columns='ticker', values='adj_close').reindex(calendar.index)
    return calendar, roster, matrix, files


def recenter_returns(blocks, weights, target_mean):
    assert np.isfinite(target_mean).all() and (target_mean > -1).all()
    gross = 1 + blocks
    centered = gross * ((1 + target_mean) / (weights @ gross)) - 1
    assert (centered > -1).all()
    np.testing.assert_allclose(weights @ centered, target_mean, rtol=0, atol=2e-12)
    return centered


def joint_blocks(history, horizon, half_life, mixture):
    assert history.ndim == 2 and len(history) > horizon
    assert np.isfinite(history).all() and (history > 0).all()
    blocks = history[horizon:] / history[:-horizon] - 1
    n = len(blocks)
    uniform = np.full(n, 1 / n)
    raw_mean = uniform @ blocks
    common_mean = (1 - mixture) * raw_mean + mixture * raw_mean.mean()
    recency = np.exp2(-np.arange(n - 1, -1, -1) / half_life)
    recency /= recency.sum()
    return [(recenter_returns(blocks, weights, common_mean), weights) for weights in (uniform, recency)]


def weighted_covariance(values, weights):
    centered = values - weights @ values
    return centered.T @ (weights[:, None] * centered)


def weighted_crps(scenarios, weights, realization):
    """Weighted empirical CRPS in O(S log S), including unequal masses."""
    order = np.argsort(scenarios)
    ordered, mass = scenarios[order], weights[order]
    half_pair_distance = mass @ (ordered * (2 * np.cumsum(mass) - mass - 1))
    return float(weights @ np.abs(scenarios - realization) - half_pair_distance)


def severe_joint_decline(returns):
    return np.mean(returns <= -0.05, axis=-1) >= 0.25


def test_formulas():
    capital = np.array([[100, 100], [120, 90], [105, 110], [125, 95]], dtype=float)
    weights = np.array([.25, .75])
    values = np.array([0., 2.])
    direct = weights @ np.abs(values - 1) - .5 * (weights[:, None] * weights * np.abs(values[:, None] - values)).sum()
    assert abs(weighted_crps(values, weights, 1.) - direct) < 1e-15
    for scenarios, probabilities in joint_blocks(capital, 2, 2, 0.):
        assert scenarios.shape == (2, 2) and abs(probabilities.sum() - 1) < 1e-15
        np.testing.assert_allclose(probabilities @ scenarios, (capital[2:] / capital[:-2] - 1).mean(axis=0))
    explicit = np.array([[-.1, -.1], [.1, .1]])
    np.testing.assert_allclose(weighted_covariance(explicit, np.array([.5, .5])), .01)
    joint = severe_joint_decline(np.array([[-.05, 0, 0, 0], [0, 0, 0, 0]]))
    assert joint.tolist() == [True, False]


def main():
    test_formulas()
    protocol = load_json(PROTOCOL)
    calendar, roster, matrix, files = load_frozen_inputs(protocol)
    start = pd.Timestamp(protocol['signals_start'])
    horizon = protocol['horizon_sessions']
    history_size = protocol['historical_sessions']
    alternatives = protocol['alternatives']
    params = (horizon, protocol['recency_half_life_sessions'], protocol['common_mean_shrinkage'])
    example_signal = pd.Timestamp(protocol['release_example'])
    prefix_dates = {start, pd.Timestamp('2014-12-31'), example_signal, pd.Timestamp('2021-11-30')}
    scores, prefix_checks, snapshot = [], [], None
    for signal, names in roster.groupby('signal_date', sort=True):
        i = calendar.index.get_loc(signal)
        begin = i - history_size + 1
        assert begin >= 0 and calendar.at[signal, 'is_month_end']
        assert calendar.daily_bar_available_at_utc.iloc[begin:i+1].le(calendar.at[signal, 'signal_at_utc']).all()
        all_prices = matrix[names.provider_ticker].iloc[begin:i+horizon+1].to_numpy(copy=True)
        history = all_prices[:history_size]
        future = all_prices[history_size:]
        source_ok = np.isfinite(history).all() and (history > 0).all()
        if not source_ok:
            for variant in alternatives:
                scores.append({'signal_date': signal.date().isoformat(), 'model': variant, 'securities': len(names),
                               'status': 'past_prices_not_consistent_with_admission'})
            continue
        scenarios = joint_blocks(history, *params)
        if signal in prefix_dates:
            altered = all_prices.copy()
            altered[history_size:] = -9999
            for first, pruned, changed in zip(scenarios, joint_blocks(history.copy(), *params),
                                              joint_blocks(altered[:history_size], *params)):
                for value, truncated, modified in zip(first, pruned, changed):
                    np.testing.assert_array_equal(value, truncated)
                    np.testing.assert_array_equal(value, modified)
            prefix_checks.append(signal.date().isoformat())
        if signal == example_signal:
            snapshot = {'security_id': names.security_id.to_numpy(dtype=str),
                        'scenario_end_date': calendar.index[begin+horizon:i+1].strftime('%Y-%m-%d').to_numpy(dtype=str)}
            for variant, (values, weights) in zip(alternatives, scenarios):
                covariance = weighted_covariance(values, weights)
                np.testing.assert_allclose(covariance, covariance.T, atol=1e-12, rtol=0)
                assert np.linalg.eigvalsh(covariance).min() >= -1e-10
                snapshot.update({f'{variant}_returns': values, f'{variant}_weights': weights,
                                 f'{variant}_covariance': covariance})
        if len(future) < horizon:
            status = 'censored_at_development_end'
            target = None
        elif not np.isfinite(future).all():
            status = 'unknown_realization_for_at_least_one_constituent'
            target = None
        else:
            status = 'observed_archive_proxy'
            target = future[-1] / history[-1] - 1
        for variant, (values, weights) in zip(alternatives, scenarios):
            loss_probability = float(weights @ severe_joint_decline(values))
            result = {'signal_date': signal.date().isoformat(), 'model': variant, 'securities': len(names),
                      'status': status, 'effective_scenarios': float(1 / (weights @ weights)),
                      'joint_decline_probability': loss_probability}
            if target is not None:
                result.update(crps=weighted_crps(values.mean(axis=1), weights, target.mean()),
                              joint_brier=(loss_probability - float(severe_joint_decline(target))) ** 2,
                              realized_joint_decline=bool(severe_joint_decline(target)))
            scores.append(result)

    assert snapshot is not None and sorted(prefix_checks) == sorted(day.date().isoformat() for day in prefix_dates)
    all_scores = pd.DataFrame(scores)
    assert all_scores.groupby('signal_date').status.nunique().eq(1).all()
    clean = all_scores.loc[all_scores.status.eq('observed_archive_proxy')]
    assert clean.groupby('signal_date').size().eq(2).all() and len(clean) > 0
    summary = clean.groupby('model').agg(dates=('crps', 'size'), mean_crps=('crps', 'mean'),
                                        mean_joint_brier=('joint_brier', 'mean'), realized_joint_rate=('realized_joint_decline', 'mean'),
                                        mean_effective_scenarios=('effective_scenarios', 'mean')).to_dict(orient='index')
    delta = summary[alternatives[1]]['mean_crps'] - summary[alternatives[0]]['mean_crps']
    winner = alternatives[1] if delta < -1e-10 else alternatives[0]
    all_scores.to_csv(OUT / 'development_scores.csv', index=False, float_format='%.10g')
    np.savez_compressed(OUT / 'example_joint_scenarios.npz', **snapshot)
    report = {'status': 'passed_one_step_development_scenarios', 'scope': protocol['dynamic_policy_scope'],
              'first_signal': all_scores.signal_date.min(), 'last_signal': all_scores.signal_date.max(),
              'dates_by_status': all_scores.loc[all_scores.model.eq(alternatives[0])].status.value_counts().to_dict(),
              'models': summary, 'recency_minus_uniform_mean_crps': delta, 'selected': winner,
              'example_constituents': len(snapshot['security_id']), 'example_scenarios': len(snapshot['scenario_end_date']),
              'future_price_tests': prefix_checks, 'tests_on_hand_examples': 4,
              'model_fits': 0, 'reserved_outcomes_read': False,
              'inputs': [*files, file_info(PROTOCOL)], 'code': file_info(Path(__file__)),
              'outputs': [file_info(OUT / name) for name in ('development_scores.csv', 'example_joint_scenarios.npz')]}
    save_json(OUT / 'verification.json', report)
    print({key: item for key, item in report.items() if key not in ('inputs', 'outputs', 'code')})


if __name__ == '__main__':
    main()
