"""Verify S02 outputs against raw bars and the existing keyed admissions."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from s02_panel import (
    ARCHIVE, BASE, FEATURES, FROZEN, KEY, NONTRADE, OUT, ROOT, SESSION_FILE, Inputs,
    WORK, assemble, checksum, load_admission_candidates, read_json,
)


def validate_signals(admissions, features, outcomes, report):
    for data in (admissions, features, outcomes):
        assert not data.duplicated(KEY).any()
    dev = admissions.loc[admissions.signal_date.le('2021-12-31')].reset_index(drop=True)
    pd.testing.assert_frame_equal(dev[KEY], features[KEY])
    pd.testing.assert_frame_equal(dev[KEY], outcomes[KEY])
    assert outcomes.label_end_date.dropna().le('2021-12-31').all()
    assert features[FEATURES].notna().all(axis=None)
    assert not set(features.columns).intersection(set(outcomes.columns) - set(KEY))
    assert not set(admissions.columns).intersection(set(outcomes.columns) - set(KEY + ['admission_pass', 'provider_ticker']))
    censored = outcomes.outcome_category.eq('right_censored')
    assert censored.equals(outcomes.signal_date.eq('2021-12-31'))
    empty = outcomes.outcome_category.ne('observed_archive_proxy')
    assert outcomes.provider_adjusted_return_proxy.isna().equals(empty)
    assert outcomes.available_at_utc.isna().equals(empty)
    assert report.loc['2022':, ['observed_archive_proxy', 'unknown', 'right_censored',
                               'next_session_quote_observed']].isna().all(axis=None)
    assert len(report) == 312 and report.index.to_period('M').is_unique
    assert report.index.to_period('M').equals(pd.period_range('2000-01', '2025-12', freq='M'))
    pd.testing.assert_series_equal(report.admitted, admissions.groupby('signal_date').size(),
                                   check_names=False, check_freq=False)
    original = pd.read_parquet(ROOT / BASE / 'local/admission_keys.parquet', columns=KEY + ['provider_ticker'])
    identical = original.merge(admissions, on=KEY, validate='one_to_one', suffixes=('_old', '_new'))
    assert len(identical) == len(original)
    assert identical.provider_ticker_old.equals(identical.provider_ticker_new)


def validate_features(admissions, features, outcomes):
    old_features = pd.read_parquet(ROOT / FROZEN / 'local/price_features.parquet')
    old = old_features.merge(features, on=KEY, suffixes=('_old', '_new'), validate='one_to_one')
    assert old_features.signal_date.le('2021-12-31').sum() == len(old)
    np.testing.assert_allclose(old[[name + '_old' for name in FEATURES]], old[[name + '_new' for name in FEATURES]],
                               rtol=0, atol=1e-12)
    test = admissions.merge(features, on=KEY, validate='one_to_one').merge(
        outcomes[KEY + ['label_end_date', 'provider_adjusted_return_proxy', 'available_at_utc']],
        on=KEY, validate='one_to_one')
    sample = test.groupby('signal_date').head(1)
    rows = pd.read_parquet(ROOT / ARCHIVE, columns=['ticker', 'date', 'source', 'close', 'adj_close'],
                           filters=[('date', '<=', pd.Timestamp('2021-12-31')),
                                    ('ticker', 'in', sample.provider_ticker.unique().tolist())])
    flags = pd.read_csv(ROOT / NONTRADE, usecols=['date', 'ticker'], parse_dates=['date'])
    flagged = set(flags[['date', 'ticker']].itertuples(index=False, name=None))
    bars = {key: frame.set_index('date').sort_index() for key, frame in rows.groupby('ticker')}
    dates = pd.read_csv(ROOT / SESSION_FILE, usecols=['date', 'daily_bar_available_at_utc'],
                        parse_dates=['date']).set_index('date')
    observed = 0
    for row in sample.itertuples(index=False):
        point = dates.index.get_loc(row.signal_date)
        dates_used = dates.index[point - 252:point + 1]
        bars_used = bars[row.provider_ticker].loc[dates_used]
        assert len(bars_used) == 253 and bars_used[['close', 'adj_close']].gt(0).all(axis=None)
        assert all((day, row.provider_ticker) not in flagged for day in dates_used)
        close = bars_used.adj_close
        differences = close.pct_change()
        reconstructed = [*(close.iloc[-1] / close.iloc[-1 - lag] - 1 for lag in (21, 63, 126, 252)),
                         *(differences.tail(lag).std(ddof=1) * np.sqrt(252) for lag in (21, 63)),
                         close.iloc[-1] / close.tail(252).max() - 1]
        np.testing.assert_allclose(reconstructed, [getattr(row, name) for name in FEATURES], rtol=0, atol=1e-12)
        if pd.notna(row.provider_adjusted_return_proxy):
            path = bars[row.provider_ticker].loc[dates.loc[row.signal_date:row.label_end_date].index]
            assert path.source.nunique() == 1
            assert pd.to_datetime(dates.at[row.label_end_date, 'daily_bar_available_at_utc'], utc=True) == row.available_at_utc
            assert row.provider_adjusted_return_proxy == path.adj_close.iloc[-1] / path.adj_close.iloc[0] - 1
            observed += 1
    return {'old_feature_rows_recomputed': len(old), 'stratified_feature_rows_recomputed': len(sample),
            'stratified_outcomes_recomputed': observed}


def validate_join_prefix(admissions, config):
    candidates = load_admission_candidates(Inputs())
    tested = list(pd.to_datetime(['2000-01-31', '2001-03-30', '2003-03-31', '2004-12-31', '2008-09-30',
                                  '2011-09-30', '2020-03-31', '2021-12-31', '2024-10-31']))
    for date in tested:
        expected = admissions.loc[admissions.signal_date.eq(date)].reset_index(drop=True)
        prefix, _ = assemble(candidates.loc[candidates.signal_date.eq(date)], config)
        pd.testing.assert_frame_equal(prefix, expected)
        next_signal = candidates.signal_date.unique()[candidates.signal_date.unique() > date].min()
        future = candidates.loc[candidates.signal_date.eq(next_signal)].assign(
            ticker='FUTURE_ERROR', provider_ticker='FUTURE_ERROR', security_id='CUSIP.000000001')
        mutated, _ = assemble(pd.concat([candidates.loc[candidates.signal_date.eq(date)], future]), config)
        pd.testing.assert_frame_equal(mutated.loc[mutated.signal_date.eq(date)].reset_index(drop=True), expected)
    return len(tested)


def verify_primary_receipts(admissions, outcomes):
    receipts = read_json(OUT / 'sp_archive_run.json')['source_receipts']
    for source in receipts:
        path = WORK / 'sp_vintage' / source['file']
        assert checksum(path) == source['sha256'] and path.stat().st_size == source['bytes']
    refs = {f"SP-WAYBACK-{source['wayback_timestamp']}": pd.to_datetime(
        source['wayback_timestamp'], format='%Y%m%d%H%M%S', utc=True) for source in receipts}
    evidence = admissions.loc[admissions.ticker_evidence_accession.isin(refs)]
    assert evidence.ticker_evidence_accession.map(refs).le(evidence.ticker_known_at_utc).all()
    terminal_sources = ('research/stages/s02/final/terminal_screen.csv', 'research/stages/s02/followup/terminal_terms.csv')
    terminal = pd.concat([pd.read_csv(ROOT / path, usecols=KEY, parse_dates=['signal_date'])
                          for path in terminal_sources], ignore_index=True).drop_duplicates()
    affected = terminal.merge(outcomes, on=KEY, validate='one_to_one')
    assert len(affected) == len(terminal) and affected.outcome_category.eq('unknown').all()
    return {'primary_archive_receipts': len(receipts), 'terminal_flags_preserved': len(affected)}


def run():
    manifest = read_json(OUT / 'run.json')
    for path, digest in (manifest['input_hashes'] | manifest['outputs']).items():
        assert checksum(ROOT / path) == digest, path
    admissions = pd.read_parquet(OUT / 'admissions.parquet')
    features = pd.read_parquet(OUT / 'price_features.parquet')
    outcomes = pd.read_parquet(OUT / 'development_outcomes.parquet')
    report = pd.read_csv(OUT / 'coverage_by_month.csv', parse_dates=['signal_date']).set_index('signal_date')
    validate_signals(admissions, features, outcomes, report)
    tested = validate_features(admissions, features, outcomes)
    tested['cutoff_join_mutation_checks'] = validate_join_prefix(admissions, manifest['configuration'])
    tested.update(verify_primary_receipts(admissions, outcomes))
    evidence = {'passed': True, 'manifest': checksum(OUT / 'run.json'), 'tests': tested,
                'script': str(Path(__file__).relative_to(ROOT)).replace('\\', '/'),
                'first_vintage_verified': False}
    (OUT / 'verification.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    run()
