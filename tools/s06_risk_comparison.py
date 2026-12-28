"""Compare three prespecified 21-session risk forecasts on the S06 development panel."""

from pathlib import Path

import numpy as np
import pandas as pd

from tools.s06_scenarios import (load_frozen_inputs, recenter_returns, severe_joint_decline,
                                 weighted_crps)
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/studies/scenario_risk_comparison'


def joint_forecasts(history, rule):
    h = rule['horizon_sessions']
    initial = rule['initial_scale_sessions']
    decay = rule['ewma_daily_decay']
    increments = np.diff(np.log(history), axis=0)
    scales = np.empty((len(increments) + 1, history.shape[1]))
    scales[:initial] = np.nan
    scales[initial] = np.mean(increments[:initial] ** 2, axis=0)
    for day in range(initial, len(increments)):
        scales[day + 1] = decay * scales[day] + (1 - decay) * increments[day] ** 2
    scales = np.sqrt(np.maximum(scales, 1e-12))
    start = np.arange(initial, len(history) - h)
    blocks = history[start + h] / history[start] - 1
    daily_ratio = np.clip(scales[-1] / scales[initial:-1], *rule['volatility_ratio_bounds'])
    filtered_increments = increments[initial:] * daily_ratio
    cumulative = np.vstack((np.zeros(history.shape[1]), np.cumsum(filtered_increments, axis=0)))
    filtered_blocks = np.expm1(cumulative[h:] - cumulative[:-h])
    assert len(filtered_blocks) == len(blocks)
    weights = np.full(len(blocks), 1 / len(blocks))
    mixture = rule['common_mean_shrinkage']
    mean = weights @ blocks
    mean = (1 - mixture) * mean + mixture * mean.mean()
    raw, filtered = (recenter_returns(values, weights, mean) for values in (blocks, filtered_blocks))
    return raw, filtered, weights


def paired_interval(delta, indices):
    return np.quantile(delta[indices].mean(axis=1), [.025, .975]).tolist()


def main():
    protocol_path = OUT / 'protocol.json'
    rule = load_json(protocol_path)
    base_protocol = ROOT / rule['input_protocol']
    calendar, roster, matrix, inputs = load_frozen_inputs(load_json(base_protocol))
    start, stop = map(pd.Timestamp, rule['forecast_period'])
    horizon = rule['horizon_sessions']
    width = rule['historical_closes']
    mix = rule['diagonal_shrinkage']
    forecasts, prefix_checks = [], []
    for signal, names in roster.loc[roster.signal_date.between(start, stop)].groupby('signal_date'):
        pos = calendar.index.get_loc(signal)
        begin = pos - width + 1
        assert begin >= 0
        assert calendar.daily_bar_available_at_utc.iloc[begin:pos + 1].le(
            calendar.at[signal, 'signal_at_utc']).all()
        prices = matrix[names.provider_ticker].iloc[begin:pos + horizon + 1].to_numpy(copy=True)
        history, future = prices[:width], prices[width:]
        row = {'signal_date': signal.date().isoformat(), 'securities': len(names)}
        if not (np.isfinite(history).all() and (history > 0).all()):
            forecasts.append({**row, 'status': 'past_prices_incomplete'})
            continue
        raw, filtered, weights = joint_forecasts(history, rule)
        base_portfolio, filtered_portfolio = [values.mean(axis=1) for values in (raw, filtered)]
        assert abs(weights @ base_portfolio - weights @ filtered_portfolio) < 1e-12
        raw_var = np.var(base_portfolio)
        diagonal_var = np.var(raw, axis=0).sum() / raw.shape[1] ** 2
        shrunk_var = (1 - mix) * raw_var + mix * diagonal_var
        filt_var = np.var(filtered_portfolio)
        if signal.strftime('%Y-%m-%d') in {'2010-07-30', '2020-03-31', '2021-11-30'}:
            altered = prices.copy()
            altered[width:] = 1
            for first, second in zip((raw, filtered, weights), joint_forecasts(altered[:width], rule)):
                np.testing.assert_array_equal(first, second)
            if len(names) > 1:
                covariance = np.cov(raw, rowvar=False, bias=True)
                np.testing.assert_allclose(shrunk_var, ((1 - mix) * covariance +
                                           mix * np.diag(np.diag(covariance))).mean(), atol=1e-14)
            prefix_checks.append(row['signal_date'])
        status = ('censored' if len(future) < horizon else
                  'observed' if np.isfinite(future).all() else 'future_prices_incomplete')
        row.update(status=status, blocks=len(weights), raw_variance=raw_var,
                   shrunk_variance=shrunk_var, filtered_variance=filt_var,
                   target_mean=float(weights @ base_portfolio))
        if status == 'observed':
            observed = future[-1] / history[-1] - 1
            basket = observed.mean()
            severe = int(severe_joint_decline(observed))
            row.update(basket_return=basket, severe_joint_decline=severe)
            surprise = (basket - row['target_mean']) ** 2
            for name, variance in zip(('raw', 'shrunk', 'filtered'), (raw_var, shrunk_var, filt_var)):
                assert variance > 0
                row[name + '_qlike'] = float(np.log(variance) + surprise / variance)
            for name, samples, values in (('raw', base_portfolio, raw),
                                          ('filtered', filtered_portfolio, filtered)):
                row[name + '_crps'] = weighted_crps(samples, weights, basket)
                row[name + '_brier'] = float((weights @ severe_joint_decline(values) - severe) ** 2)
        forecasts.append(row)

    scores = pd.DataFrame(forecasts)
    observed = scores.loc[scores.status.eq('observed')].reset_index(drop=True)
    assert len(prefix_checks) == 3 and len(observed) >= 12
    metrics = [name for name in observed if name.endswith(('_qlike', '_crps', '_brier'))]
    rng = np.random.default_rng(5182)
    n, width = len(observed), 6
    starts = rng.integers(0, n - width + 1, size=(4000, (n + width - 1) // width))
    indices = (starts[..., None] + np.arange(width)).reshape(4000, -1)[:, :n]
    pairwise = {}
    for metric in metrics:
        name, measure = metric.split('_')
        if name != 'raw':
            delta = (observed[metric] - observed['raw_' + measure]).to_numpy()
            pairwise[metric] = {'mean_delta': float(delta.mean()), 'interval_95': paired_interval(delta, indices)}
    output = OUT / 'scores.csv'
    scores.to_csv(output, index=False, float_format='%.11g')
    result = {'development_end': str(stop.date()), 'statuses': scores.status.value_counts().to_dict(),
              'prefix_checks': prefix_checks, 'means': observed[metrics].mean().to_dict(),
              'paired_vs_raw': pairwise, 'inputs': [*inputs, file_info(base_protocol), file_info(protocol_path)],
              'code': [file_info(Path(__file__)), file_info(ROOT / 'tools/s06_scenarios.py')],
              'outputs': [file_info(output)]}
    save_json(OUT / 'result.json', result)
    print({key: value for key, value in result.items() if key not in ('inputs', 'code', 'outputs')})


if __name__ == '__main__':
    main()
