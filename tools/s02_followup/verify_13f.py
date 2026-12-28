"""Independently check the early admission file, features and proxy ratios."""

import json
import math
from pathlib import Path

import pandas as pd

from audit_13f import LOCAL, digest, frozen, read_json
from collect_13f import OUT, ROOT, json_file


def check_equal(actual, expected):
    assert math.isclose(actual, expected, rel_tol=2e-12, abs_tol=2e-12), (actual, expected)


def main():
    run = read_json(OUT / 'run.json')
    for source, checksum in run['input_hashes'].items():
        assert digest(ROOT / source) == checksum, source
    for output, checksum in run['outputs'].items():
        assert digest(OUT / output) == checksum, output
    manifest = read_json(OUT / 'source_manifest.json')
    originals = {item['accession']: item for item in manifest['filings']}
    for item in [manifest['submissions'], *originals.values()]:
        assert digest(ROOT / item['file']) == item['sha256'], item['file']
    source_text = {accession: (ROOT / item['file']).read_text(encoding='ascii', errors='replace').splitlines()
                   for accession, item in originals.items()}
    for source in frozen.load_json('historical_source_manifest.json')['old_spy']:
        originals[source['accession']] = source

    rows = pd.read_parquet(LOCAL / 'early_admissions.parquet')
    admissions = rows.loc[rows.analytical_eligible].copy()
    labels = pd.read_parquet(LOCAL / 'early_outcomes.parquet')
    assert len(rows) == 29488
    assert len(admissions) == len(labels) == int(run['metrics']['total_early_audit_admissions'])
    assert not admissions.duplicated(['signal_date', 'security_id']).any()
    assert not admissions.duplicated(['signal_date', 'provider_ticker']).any()
    assert labels.loc[labels.status.ne('observed_archive_proxy'), 'provider_adjusted_return_proxy'].isna().all()

    all_bars = pd.read_csv(frozen.SESSIONS, usecols=['date', 'is_month_end', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date').loc[:run['data_period']['end']]
    market = pd.read_parquet(frozen.ARCHIVE, columns=['date', 'ticker', 'source', 'close', 'adj_close'], filters=[
        ('date', '>=', all_bars.index[0]), ('date', '<=', all_bars.index[-1]),
        ('ticker', 'in', admissions.provider_ticker.unique().tolist())])
    nontrade = pd.read_csv(frozen.NONTRADE, usecols=['date', 'ticker'], parse_dates=['date'])
    marked = set(nontrade.itertuples(index=False, name=None))
    source_valid = run['configuration']['id'] == 's02-13f-early-disclosure-audit-v1'
    assert source_valid
    accepted_sources = set(frozen.load_json('protocol.json')['candidate_price_sources'])
    validity_rules = market.close.gt(0) & market.adj_close.gt(0) & market.source.isin(accepted_sources)
    assert not market.duplicated(['date', 'ticker']).any()
    market = market.loc[validity_rules]
    bar_by_provider = {ticker: group.set_index('date').reindex(all_bars.index) for ticker, group in market.groupby('ticker')}
    monthly = all_bars.loc[all_bars.is_month_end]
    last_price_checks, fund_price_checks = 0, 0
    for row in admissions.itertuples(index=False):
        report = originals[row.ticker_accession]
        membership = originals[row.membership_accession]
        assert row.ticker_observed_date == pd.Timestamp(report['report_date'])
        assert pd.Timestamp(report['accepted_at_utc']) <= row.ticker_available_at_utc < row.signal_at_utc
        assert pd.Timestamp(membership['accepted_at_utc']) <= row.membership_available_at_utc < row.signal_at_utc
        line = source_text[row.ticker_accession][int(row.ticker_line) - 1]
        assert {row.security_id.split('.')[1], row.ticker} <= set(line.split())
        bar = bar_by_provider[row.provider_ticker]
        path = bar.loc[row.first_warmup_bar:row.signal_date, 'adj_close']
        assert len(path) == 253 and path.notna().all()
        assert all((date, row.provider_ticker) not in marked for date in path.index)
        anchor_dates = pd.to_datetime(row.anchor_dates.split('|'))
        anchor_prices = [float(value) for value in row.anchor_nominal_prices.split('|')]
        sources_by_anchor = row.anchor_accessions.split('|')
        assert len(anchor_dates) == len(set(anchor_dates)) == len(anchor_prices) == len(sources_by_anchor) == row.anchor_count
        for date, sources in zip(anchor_dates, sources_by_anchor):
            assert date <= row.signal_date and (date, row.provider_ticker) not in marked
            for accession in sources.split('+'):
                source = originals[accession]
                after_filing = (pd.Timestamp(source['filing_date']) + pd.Timedelta(days=1)).tz_localize('America/New_York')
                assert max(after_filing, pd.Timestamp(source['accepted_at_utc'])) < row.signal_at_utc
                assert date == all_bars.index.asof(pd.Timestamp(source['report_date']))
                fund_price_checks += 1
        assert anchor_dates.min() <= row.first_warmup_bar
        ratios = bar.loc[anchor_dates, 'close'].to_numpy() / anchor_prices
        check_equal(max(abs(ratio / ratios[0] - 1) for ratio in ratios), row.max_relative_anchor_error)
        assert row.max_relative_anchor_error <= .0005
        for span in (21, 63, 126, 252):
            check_equal(path.pct_change(span).iloc[-1], getattr(row, f'momentum_{span}'))
        for span in (21, 63):
            check_equal(path.pct_change().tail(span).std() * math.sqrt(252),
                        getattr(row, f'volatility_{span}_annualized'))
        check_equal(path.iloc[-1] / path.tail(252).max() - 1, row.drawdown_252)

    observed = labels.loc[labels.status.eq('observed_archive_proxy')]
    for row in observed.itertuples(index=False):
        assert row.label_end_date == monthly.index[monthly.index.get_loc(row.signal_date) + 1]
        path = bar_by_provider[row.provider_ticker].loc[row.signal_date:row.label_end_date]
        assert path.source.nunique(dropna=False) == 1 and path.adj_close.notna().all()
        assert all((date, row.provider_ticker) not in marked for date in path.index)
        assert row.label_assumed_at_utc == pd.Timestamp(monthly.at[row.label_end_date, 'daily_bar_available_at_utc'])
        check_equal(row.provider_adjusted_return_proxy, path.adj_close.iloc[-1] / path.adj_close.iloc[0] - 1)
        last_price_checks += 1

    comparison = pd.read_csv(OUT / 'coverage_by_signal.csv', parse_dates=['signal_date']).set_index('signal_date')
    baseline = pd.read_csv(ROOT / 'research/stages/s02/final/coverage_2000_2025.csv', usecols=['signal_date', 'admitted'],
                           parse_dates=['signal_date']).set_index('signal_date')
    additions = comparison.added_on_zero_baseline_dates.gt(0)
    floor = comparison.passes_200_standalone & additions
    combined = floor & comparison.observed_proxies.div(comparison.eligible_in_13f_audit).ge(.95)
    total = baseline.admitted.copy()
    total.loc[comparison.index[additions]] += comparison.loc[additions, 'added_on_zero_baseline_dates']
    overlap_path = ROOT / 'research/stages/s02/final/local/admission_keys.parquet'
    identity_fields = ['signal_date', 'security_id', 'membership_accession', 'ticker', 'provider_ticker']
    interval = [('signal_date', '>=', pd.Timestamp('2004-09-01')), ('signal_date', '<=', pd.Timestamp('2004-11-30'))]
    previous = pd.read_parquet(overlap_path, columns=identity_fields, filters=interval)
    current = admissions.loc[admissions.signal_date.between(interval[0][2], interval[1][2]), identity_fields]
    joint = previous.merge(current, on=identity_fields[:2], how='outer', indicator=True, validate='one_to_one')
    both = joint.loc[joint._merge.eq('both')]
    for field in identity_fields[2:]:
        assert both[f'{field}_x'].eq(both[f'{field}_y']).all()
    overlap_counts = joint.groupby(['signal_date', '_merge'], observed=False).size().unstack(fill_value=0)
    overlap_counts['distinct_issue_keys'] = overlap_counts.sum(axis=1)
    overlap_counts['passes_200'] = overlap_counts.distinct_issue_keys.ge(200)
    overlap_counts.to_csv(OUT / 'overlap_sep_nov_2004.csv')
    checks = {'status': 'passed', 'admission_rows_recomputed': len(admissions), 'anchor_document_dates_checked': fund_price_checks,
              'numerical_fields_recomputed': 7 * len(admissions), 'outcomes_recomputed': last_price_checks,
              'months_with_no_baseline_or_added_admissions': int(total.eq(0).sum()),
              'months_with_200_baseline_or_added_admissions': int(total.ge(200).sum()),
              'baseline_and_added_rows': int(total.sum()), 'added_months_200_and_95pct_proxy': int(combined.sum()),
              'uncovered_signal_dates': total.index[total.eq(0)].strftime('%Y-%m-%d').tolist(),
              'matched_overlaps_with_same_membership_and_ticker': len(both),
              'overlap_input_sha256': digest(overlap_path),
              'overlap_output_sha256': digest(OUT / 'overlap_sep_nov_2004.csv'),
              'verifier_sha256': digest(Path(__file__).resolve())}
    json_file(OUT / 'verification.json', checks)
    print(json.dumps(checks, indent=2))


if __name__ == '__main__':
    main()
