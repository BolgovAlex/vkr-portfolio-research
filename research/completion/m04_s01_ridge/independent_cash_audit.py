"""Reconcile the terminal S01 forecast pair from preserved ledger and score rows."""

from collections import defaultdict
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd


P = Path(__file__).parent
D = Decimal


def cash_case(row):
    series, fees, sold, batches = {}, defaultdict(D), defaultdict(D), {}
    for trade_date, key, quantity, price, fee in row['fills_common']:
        quantity, price, fee = map(D, (quantity, price, fee))
        assert (trade_date, key) not in batches
        batches[trade_date, key] = (quantity, price, fee)
        assert fee == abs(quantity) * price / 1000
        fees[trade_date] += fee
        sold[trade_date] += abs(quantity) * price
    decisions = row['decisions']
    requested = {}
    for signal, orders in row['orders_common']:
        execution = decisions[signal]['after_trade']['execution_session']
        for key, quantity, limit in orders:
            request = execution, key
            assert request not in requested
            requested[request] = D(quantity), D(limit)
    for fill, (quantity, price, _) in batches.items():
        requested_quantity, limit = requested[fill]
        assert requested_quantity == quantity
        assert (price - limit) * quantity <= 0
    parts = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
    for mark in row['daily_common']:
        session = mark['date']
        assert session not in series
        series[session] = D(mark['nav_usd'])
        assert series[session] == sum(D(mark[name]) for name in parts)
    assert list(series) == sorted(series) and len(series) == row['common_marks'] == 503
    peak, drawdown = D(0), D(0)
    for current in series.values():
        peak = max(peak, current)
        drawdown = max(drawdown, 1 - current / peak)
    turnover = sum(amount / (series[key] + fees[key]) for key, amount in sold.items()) / 2
    return series, {'drawdown': str(drawdown), 'annualized_turnover': str(turnover),
                    'fees_usd': str(sum(fees.values())), 'orders': len(requested), 'fills': len(batches),
                    'unfilled': len(requested) - len(batches)}


def circular_block(samples):
    rng = np.random.default_rng(1729)
    # Draw each contiguous block as an explicit circular gather.
    buckets = rng.integers(0, len(samples), size=(10000, 4))
    values = samples[(buckets[..., None] + np.arange(6)) % len(samples)]
    return np.quantile(values.reshape(10000, -1).mean(axis=1), [.025, .975])


def main(path):
    root = Path(path)
    report = json.loads((P / 'summary.json').read_text())
    expected = report['execution']['performance']
    historical = root / 'research/completion/m03_s01_monthly_replay_r2/gamma_3.json.gz'
    before = json.loads(gzip.decompress(historical.read_bytes()))['rerun']['methods']['kelly']
    after = json.loads(gzip.decompress((P / 'kelly_ridge.json.gz').read_bytes()))
    assert list(before['decisions']) == list(after['decisions'])
    for signal in before['decisions']:
        original, changed = before['decisions'][signal], after['decisions'][signal]
        assert original['selection_draws_sha256'] == changed['selection_draws_sha256']
        assert original['after_trade']['execution_session'] == changed['after_trade']['execution_session']
        assert changed['s01_monthly_target']['forecast_input'] == 'causal_ridge_residual'
    with localcontext() as terms:
        terms.prec = 60
        old, old_stats = cash_case(before)
        new, new_stats = cash_case(after)
        assert list(old) == list(new)
        assert old[list(old)[0]] == new[list(new)[0]] == D(100_000)
        assert str(new[list(new)[-1]] - old[list(old)[-1]]) == expected['candidate_minus_control_terminal_nav_usd']
        for chosen, summary in zip(expected['execution'].values(), (old_stats, new_stats), strict=True):
            assert D(summary['fees_usd']) == D(chosen['fees_usd'])
            assert abs(D(summary['drawdown']) - D(chosen['maximum_daily_drawdown'])) < D('1e-55')
            assert abs(D(summary['annualized_turnover']) - D(chosen['annualized_normalized_turnover'])) < D('1e-55')
        dates = [entry['after_trade']['execution_session'] for entry in before['decisions'].values()]
        delta = np.array([float((new[right] * old[left] / (new[left] * old[right])).ln())
                          for left, right in zip(dates[:-1], dates[1:], strict=True)])
    assert len(delta) == 24
    annual = float(np.expm1(12 * delta.mean()))
    interval = np.expm1(12 * circular_block(delta))
    inference = expected['monthly_inference']
    np.testing.assert_allclose(annual, inference['annual_relative_effect'], atol=1e-16, rtol=0)
    np.testing.assert_allclose(interval, inference['intervals_by_block_months']['6']['annual_relative_interval'],
                               atol=1e-16, rtol=0)
    forecast = pd.read_csv(P / 'monthly.csv')
    forecast_deltas = {}
    for name in ('mse', 'centered_mse', 'rank_ic'):
        difference = (forecast[f'ridge_{name}'] - forecast[f'baseline_{name}']).to_numpy()
        forecast_deltas[name] = {'ridge_minus_baseline': float(difference.mean()),
                                 'descriptive_block_6_95pct': circular_block(difference).tolist()}
    print(json.dumps({'compared_cash_dates': len(old), 'matched_selection_draws_and_decision_times': len(dates),
                      'compared_months': len(delta), 'annual_relative_effect': annual, 'paired_interval': interval.tolist(),
                      'historical_account': old_stats, 'ridge_account': new_stats,
                      'forecast_deltas': forecast_deltas}, indent=2))


if __name__ == '__main__':
    import sys

    main(sys.argv[1])
