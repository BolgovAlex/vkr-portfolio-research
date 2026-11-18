"""Verify saved proxy arithmetic, information times and cutoff invariance."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.s02_final import build
from tools.s02_outcomes import build as history


PROXY_FIELDS = [*build.KEY, 'label_end_date', 'snapshot_status', 'assumed_available_at_utc',
                'provider_adjusted_return_proxy', 'price_source_code']


def verify_output_fields(output, dates, signals, prices, config):
    assert not output.duplicated(build.KEY).any()
    keys = output.merge(signals[build.KEY], on=build.KEY, validate='one_to_one')
    assert len(keys) == len(output) == len(signals)
    observed = output.snapshot_status.eq(build.OBSERVED)
    assert output.provider_adjusted_return_proxy.notna().equals(observed)
    assert output.assumed_available_at_utc.notna().equals(observed)
    assert output.price_source_code.notna().equals(observed)
    eligible = output.loc[observed]
    quote_fields = ['date', 'ticker', 'adj_close', 'source']
    p = prices[quote_fields].rename(columns={'ticker': 'provider_ticker'})
    a = eligible.merge(p.rename(columns={'date': 'signal_date', 'adj_close': 'start_price', 'source': 'start_source'}),
                       on=['signal_date', 'provider_ticker'], validate='one_to_one')
    a = a.merge(p.rename(columns={'date': 'label_end_date', 'adj_close': 'end_price', 'source': 'end_source'}),
                on=['label_end_date', 'provider_ticker'], validate='many_to_one')
    assert len(a) == len(eligible)
    assert a.start_source.eq(a.end_source).all()
    assert (a.start_price > 0).all() and (a.end_price > 0).all()
    np.testing.assert_array_equal(a.end_price.div(a.start_price).sub(1), a.provider_adjusted_return_proxy)
    calendar_dates = dates.index[dates.is_month_end]
    expected_end = output.signal_date.map(dict(zip(calendar_dates[:-1], calendar_dates[1:])))
    pd.testing.assert_series_equal(output.label_end_date, expected_end, check_names=False)
    assigned = eligible.label_end_date.map(dates.daily_bar_available_at_utc)
    np.testing.assert_array_equal(assigned, eligible.assumed_available_at_utc)
    assert assigned.lt(eligible.label_end_date.map(dates.signal_at_utc)).all()
    assert output.label_end_date.dropna().le(pd.Timestamp(config['development_end'])).all()
    assert output.loc[~observed, ['assumed_available_at_utc', 'provider_adjusted_return_proxy']].isna().all().all()
    assert not output.loc[observed, 'provider_adjusted_return_proxy'].lt(-1).any()
    return dict(all_keys_matched=len(output), independently_recomputed_ratios=len(a),
                timestamps_matched=len(assigned), unknown_values_empty=int((~observed).sum()))


def verify_prefixes(output, dates, signals, proxies, paths, terminal):
    monthly = dates.index[dates.is_month_end]
    following = dict(zip(monthly[:-1], monthly[1:]))
    prices, nontrade, endings, sources = paths
    checks = []
    for date in pd.to_datetime(['2005-09-30', '2008-09-30', '2008-10-31', '2011-09-30', '2013-09-30',
                                '2016-08-31', '2020-03-31', '2021-11-30']):
        end = following[date]
        assumed = dates.at[end, 'daily_bar_available_at_utc']
        current = signals.loc[signals.signal_date.eq(date)]
        tickers = current.provider_ticker.unique()
        p = prices.loc[prices.ticker.isin(tickers) & prices.date.ge(date)].copy()
        flags = nontrade.loc[nontrade.ticker.isin(tickers) & nontrade.date.ge(date)].copy()
        future_p = p.date.gt(end)
        future_docs = proxies.available_at_utc.gt(assumed) | proxies.meeting_date.gt(end)
        prefix_dates = dates.loc[date:end]
        prefix_archive = history.Archive(prefix_dates, tickers, p.loc[~future_p], flags.loc[flags.date.le(end)],
                                         {key: value for key, value in endings.items() if value <= end}, sources)
        prefix_identity = build.DatedIdentity(proxies.loc[~future_docs])
        prefix_terminal = set(terminal.loc[terminal.effective_date.le(end), build.KEY].itertuples(index=False, name=None))
        in_prefix = build.labels(current, prefix_dates, pd.DatetimeIndex([date, end]), prefix_archive, prefix_identity,
                                 prefix_terminal)
        expected = output.loc[output.signal_date.eq(date), PROXY_FIELDS]
        pd.testing.assert_frame_equal(expected.reset_index(drop=True), in_prefix[PROXY_FIELDS], check_dtype=False)

        p.loc[future_p, 'adj_close'] = np.nan
        p.loc[future_p, 'close'] = -1
        later = proxies.copy()
        later.loc[future_docs, 'cusip'] = '000000000'
        later.loc[future_docs, 'ticker'] = current.ticker.iloc[0]
        mutated_archive = history.Archive(dates.loc[date:], tickers, p, flags, endings, sources)
        all_terminals = set(terminal[build.KEY].itertuples(index=False, name=None))
        after_mutation = build.labels(current, dates, monthly, mutated_archive, build.DatedIdentity(later),
                                      all_terminals)
        pd.testing.assert_frame_equal(expected.reset_index(drop=True), after_mutation[PROXY_FIELDS], check_dtype=False)

        # A common positive rescaling of both endpoints cancels. Revisions that scale them differently do not.
        for ticker in tickers:
            prefix_archive.adjusted[:, prefix_archive.ticker_idx[ticker]] *= 3.1
        scaled = build.labels(current, prefix_dates, pd.DatetimeIndex([date, end]), prefix_archive, prefix_identity,
                              prefix_terminal)
        np.testing.assert_allclose(expected.provider_adjusted_return_proxy, scaled.provider_adjusted_return_proxy,
                                   atol=2e-15, rtol=0, equal_nan=True)
        assert np.array_equal(scaled.snapshot_status, expected.snapshot_status)
        checks.append(dict(signal_date=str(date.date()), horizon_end=str(end.date()), rows=len(expected),
                           later_quote_rows_removed_or_changed=int(future_p.sum()),
                           later_observations_removed_or_changed=int(future_docs.sum()),
                           prefix='passed', future_mutation='passed', uniform_adjustment_scaling='passed'))
    return checks


def verify_delayed_identity():
    epoch = pd.Timestamp('2020-01-31')
    midpoint = pd.Timestamp('2020-02-15')
    end = pd.Timestamp('2020-02-28')
    assumed = pd.Timestamp('2020-02-28T22:00:00Z')
    later = pd.Timestamp('2020-03-01T05:00:00Z')
    row = next(pd.DataFrame([dict(security_id='CUSIP.111111111', ticker='OLD',
                                  ticker_meeting_date=epoch)]).itertuples(index=False))
    conflict = pd.DataFrame([dict(cusip='222222222', ticker='OLD', meeting_date=midpoint, available_at_utc=later)])
    index = build.DatedIdentity(conflict)
    assert not index.conflicts(row, end, assumed)
    assert index.conflicts(row, end, later)
    assert not index.conflicts(row, epoch, later)
    assert build.DatedIdentity(conflict.assign(available_at_utc=assumed)).conflicts(row, end, assumed)


def main():
    out = build.OUT
    run = history.read_json(out / 'run.json')
    config = run['configuration']
    all_hashes = {**run['input_hashes'], **run['outputs'], 'tools/s02_final/build.py': run['code_version_or_hash']}
    for rel, expected in all_hashes.items():
        assert history.digest(ROOT / rel) == expected, rel
    dates, signal, proxies, paths, terminal, admissions, _, _, _ = build.read_prior_inputs(config)
    actual = pd.read_parquet(build.LOCAL / 'development_proxies.parquet')
    coverage = pd.read_csv(out / 'coverage_2000_2025.csv', parse_dates=['signal_date'])
    grid_dates = build.read_calendar().loc[config['target_start']:config['target_end']]
    np.testing.assert_array_equal(coverage.signal_date, grid_dates.index[grid_dates.is_month_end])
    assert len(coverage) == 312
    assert coverage.admitted.sum() == len(admissions)
    reserved = coverage.signal_date.gt(pd.Timestamp(config['development_end']))
    assert reserved.sum() == 48 and coverage.loc[reserved, 'outcome_scope'].eq('not_computed').all()
    assert coverage.loc[reserved, ['mature', 'proxy_observed', 'proxy_unknown', 'right_censored']].isna().all().all()
    assert coverage.loc[~reserved, 'admitted'].eq(coverage.loc[~reserved, 'mature'] +
                                               coverage.loc[~reserved, 'right_censored']).all()
    separate = actual.merge(terminal[build.KEY], on=build.KEY, validate='one_to_one')
    assert len(separate) == len(terminal) == 6
    assert separate.snapshot_status.eq('primary_terminal_rights_unvalued').all()
    assert separate.provider_adjusted_return_proxy.isna().all()
    counts = verify_output_fields(actual, dates, signal, paths[0], config)
    prefix = verify_prefixes(actual, dates, signal, proxies, paths, terminal)
    verify_delayed_identity()
    result = dict(status='passed', hashes_verified=len(all_hashes), full_grid_months=len(coverage),
                  final_period_months_only_counted=int(reserved.sum()), terminal_issues_unvalued=len(separate),
                  **counts, signal_prefix_checks=prefix, identity_document_time_synthetic_cases=4,
                  code_sha256=history.digest(Path(__file__)))
    history.write_json(out / 'verification.json', result)
    print(f"Verified {counts['independently_recomputed_ratios']} ratios and {len(prefix)} prefixes.")


if __name__ == '__main__':
    main()
