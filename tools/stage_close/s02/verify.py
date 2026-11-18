"""Verify hashes, point-in-time boundaries and replay actual signal prefixes."""

import json

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from build import FEATURES, KEY, LOCAL, build_signals, load_calendar, load_json, load_quotes, load_reports
from collect import OUT, ROOT, digest, json_file


def compare(expected, rebuilt):
    if expected.empty:
        assert rebuilt.empty
        return
    columns = [col for col in expected if col != 'status']
    assert set(columns).issubset(rebuilt.columns)
    assert_frame_equal(expected[columns].sort_values(KEY).reset_index(drop=True),
                       rebuilt[columns].sort_values(KEY).reset_index(drop=True), check_dtype=False)


def main():
    manifest = load_json('build_manifest.json')
    checked = {**manifest['input_hashes'], **manifest['outputs']}
    for file, wanted in checked.items():
        assert digest(ROOT / file) == wanted, f'Unexpected version of {file}'
    config = load_json('protocol.json')
    dates = load_calendar()
    holdings, proxies, _ = load_reports()
    bar_quotes, providers = load_quotes(dates, proxies, config)
    panel = pd.read_parquet(LOCAL / 'eligibility.parquet')
    features = pd.read_parquet(LOCAL / 'price_features.parquet')
    outcomes = pd.read_parquet(LOCAL / 'outcome_diagnostics.parquet')
    coverage = pd.read_csv(OUT / 'coverage_by_signal.csv', parse_dates=['signal_date'])
    selected = panel.loc[panel.analytical_eligible]
    keys = ['signal_date', 'security_id']
    assert selected[keys].merge(features[keys], on=keys, how='inner', validate='one_to_one').shape[0] == len(features) == len(selected)
    assert selected[keys].merge(outcomes[keys], on=keys, how='inner', validate='one_to_one').shape[0] == len(outcomes) == len(selected)
    assert not selected.duplicated(['signal_date', 'provider_ticker']).any()
    assert (panel.membership_available_at_utc <= panel.signal_at_utc).all()
    assert (selected.ticker_known_at_utc <= selected.signal_at_utc).all()
    assert (selected.ticker_known_at_utc < selected.ticker_expiry_utc).all()
    assert (selected.ticker_meeting_date < selected.signal_date).all()
    assert (selected.signal_at_utc < selected.ticker_expiry_utc).all()
    assert selected.ticker_fresh.all() and selected.has_signal_quote.all()
    assert selected.warmup_sessions.eq(config['warmup_sessions_including_signal']).all()
    assert selected.max_relative_anchor_error.le(config['matching_relative_tolerance']).all()
    assert features.columns.tolist() == [*keys, *FEATURES]
    assert outcomes.loc[outcomes.provider_adjusted_return_proxy.notna(), 'label_available_at_utc'].notna().all()
    assert outcomes.loc[outcomes.provider_adjusted_return_proxy.isna(), 'label_available_at_utc'].isna().all()
    ended = outcomes.label_end_date.notna()
    assert (outcomes.loc[ended, 'label_end_date'] > outcomes.loc[ended, 'signal_date']).all()
    assert outcomes.loc[~ended, 'outcome_status'].eq('right_censored_at_end_2025').all()
    assert coverage.signal_date.tolist() == list(dates.loc[dates.is_month_end].loc['2000':'2025'].index)
    assert coverage.unknown_outcomes.sum() == outcomes.provider_adjusted_return_proxy.isna().sum()

    tested = []
    for date in ('2000-01-31', '2004-12-31', '2005-01-31', '2008-12-31', '2009-03-31', '2010-06-30',
                 '2012-05-31', '2014-11-28', '2018-12-31', '2019-11-29', '2020-03-31', '2021-12-31',
                 '2022-09-30', '2023-03-31', '2023-08-31', '2024-08-30', '2025-12-31'):
        signal = pd.Timestamp(date)
        at = dates.at[signal, 'signal_at_utc']
        old_portfolio = holdings.loc[holdings.available_at_utc.le(at)]
        old_proxy = proxies.loc[proxies.available_at_utc.le(at)]
        current = panel.loc[panel.signal_date.eq(signal)]
        numbers = features.loc[features.signal_date.eq(signal)].sort_values(keys).reset_index(drop=True)
        has_history = bar_quotes['close'].loc[:signal].notna().any(axis=0)
        known_keys = set(has_history.index[has_history])
        old_providers = {ticker: tuple(candidate for candidate in candidates if candidate in known_keys)
                         for ticker, candidates in providers.items()}
        pruned = {field: frame.loc[:signal, has_history] for field, frame in bar_quotes.items()}
        rebuilt, _ = build_signals(old_portfolio, old_proxy, dates.loc[:signal], pruned, old_providers, config, [signal])
        compare(current, rebuilt)
        future_portfolio = holdings.loc[holdings.available_at_utc.gt(at)].assign(
            value_usd=888., price_reported=88., issuer_key='future_rewrite', membership_known=False)
        future_proxy = proxies.loc[proxies.available_at_utc.gt(at)].assign(ticker='FUTURE_REWRITE')
        corrupted = {name: df.copy() for name, df in bar_quotes.items()}
        for df in corrupted.values():
            df.loc[df.index > signal, :] = -10
        replayed, _ = build_signals(pd.concat([old_portfolio, future_portfolio]), pd.concat([old_proxy, future_proxy]),
                                    dates, corrupted, providers, config, [signal])
        compare(current, replayed)
        if len(numbers):
            for trial in [rebuilt, replayed]:
                actual = trial.loc[trial.analytical_eligible, numbers.columns].sort_values(keys).reset_index(drop=True)
                assert_frame_equal(numbers, actual, check_dtype=False, rtol=2e-13, atol=2e-13)
        tested.append({'signal_date': date, 'all_rows': len(current), 'eligible_rows': len(numbers),
                       'removed_future_only_quote_series': len(has_history) - len(known_keys),
                       'removed_future_inputs': 'pass', 'changed_future_membership_prices_tickers': 'pass'})

    # A second calculation uses independent pandas returns and volatility formulas.
    sample = selected.iloc[np.linspace(0, len(selected) - 1, num=48, dtype=int)]
    idx = features.set_index(keys)
    quotes = bar_quotes['adj_close']
    for item in sample.itertuples(index=False):
        trace = quotes.loc[:item.signal_date, item.provider_ticker].tail(253)
        assert trace.size == 253 and trace.notna().all()
        result = idx.loc[(item.signal_date, item.security_id)]
        for lag in (21, 63, 126, 252):
            assert np.isclose(trace.pct_change(lag).iat[-1], result[f'momentum_{lag}'], rtol=2e-13, atol=2e-13)
        for lag in (21, 63):
            expected = trace.pct_change().tail(lag).std(ddof=1) * np.sqrt(252)
            assert np.isclose(expected, result[f'volatility_{lag}_annualized'], rtol=2e-13, atol=2e-13)
        drawdown = trace.iloc[-1] / trace.tail(252).max() - 1
        assert np.isclose(drawdown, result.drawdown_252, rtol=2e-13, atol=2e-13)

    results = {'status': 'passed', 'hashes_checked': len(checked), 'eligible_rows_checked': len(selected),
               'calendar_rows_checked': len(coverage), 'independent_feature_rows_checked': len(sample),
               'tested_signal_prefixes': tested, 'first_price_vendor_vintage_proven': False,
               'unknown_delisting_payoffs_recovered': False}
    json_file(OUT / 'verification.json', results)
    print(json.dumps({key: val for key, val in results.items() if key != 'tested_signal_prefixes'}, indent=2))


if __name__ == '__main__':
    main()
