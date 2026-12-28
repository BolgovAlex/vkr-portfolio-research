"""Independently recompute the accepted rows and combined 312-month coverage."""

from collections import Counter
import re

import numpy as np
import pandas as pd

from collect_prospectus import LOCAL, OUT, ROOT, json_file
from replay import KEYS, digest, frozen, read_json


def main():
    reports = [read_json(OUT / f'pass{number}/run.json') for number in (1, 2)]
    for run in reports:
        for name, checksum in (run['input_hashes'] | run['outputs']).items():
            assert digest(ROOT / name) == checksum, name
    receipts = read_json(OUT / 'source_manifest.json')['filings']
    original_lines = {}
    aliases = pd.read_parquet(LOCAL / 'pass1_aliases.parquet').set_index(['accession', 'line_no'])
    first_pass = pd.read_parquet(LOCAL / 'pass1_admission.parquet')
    second_pass = pd.read_parquet(LOCAL / 'pass2_additions.parquet')
    admission = pd.concat([first_pass, second_pass], ignore_index=True)
    assert not admission.duplicated(KEYS).any()
    assert (admission.membership_available_at_utc < admission.signal_at_utc).all()
    assert (admission.ticker_available_at_utc < admission.signal_at_utc).all()
    assert (admission.cusip_available_at_utc < admission.signal_at_utc).all()
    for ref in set(admission.ticker_accession):
        source = next(item for item in receipts if item['accession'] == ref)
        path = ROOT / source['file']
        assert digest(path) == source['sha256']
        original_lines[ref] = path.read_text(encoding='latin1').splitlines()
    cusip_metadata = ROOT / 'research/stages/s02/followup/local/13f_stock_rows.parquet'
    cusips = pd.read_parquet(cusip_metadata).set_index(['accession', 'line_no'])
    filing_13f = read_json(ROOT / 'research/stages/s02/followup/source_manifest.json')['filings']
    raw_13f = {}
    for ref in set(admission.cusip_accession):
        source = next(item for item in filing_13f if item['accession'] == ref)
        path = ROOT / source['file']
        assert digest(path) == source['sha256']
        raw_13f[ref] = path.read_text(encoding='latin1').splitlines()
    settings = frozen.load_json('protocol.json')
    closes = pd.read_parquet(frozen.ARCHIVE, columns=['date', 'ticker', 'close', 'adj_close', 'source'], filters=[
        ('date', '>=', pd.Timestamp('1998-09-30')), ('date', '<=', pd.Timestamp('2002-05-31')),
        ('ticker', 'in', sorted(admission.provider_ticker.unique()))])
    no_trade = pd.read_csv(frozen.NONTRADE, usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    closes = closes.merge(no_trade.assign(no_trade=True), on=['date', 'ticker'], how='left', validate='one_to_one')
    closes = {key: group.set_index('date') for key, group in closes.groupby('ticker')}
    calendar = frozen.load_calendar().loc[:'2002-05-31']
    expected = pd.concat([pd.read_parquet(LOCAL / f'pass{number}_outcomes.parquet') for number in (1, 2)])
    outcomes = expected.set_index(KEYS)
    assert outcomes.index.is_unique
    assert len(admission) == len(outcomes)
    month_ends = calendar.index[calendar.is_month_end]
    qc = Counter()
    rows = []
    for row in admission.itertuples(index=False):
        alias = aliases.loc[(row.ticker_accession, row.ticker_line)]
        raw = original_lines[row.ticker_accession][int(row.ticker_line) - 1]
        assert re.search(rf'(?<![A-Z0-9]){re.escape(row.ticker)}(?![A-Z0-9])', raw)
        assert alias.issuer_name in raw and alias.issuer_key == row.issuer_key
        assert alias.available_at_utc == row.ticker_available_at_utc
        cusip_row = cusips.loc[(row.cusip_accession, row.cusip_line)]
        assert row.security_id == f'CUSIP.{cusip_row.cusip}'
        assert cusip_row.available_at_utc == row.cusip_available_at_utc
        assert re.search(rf'(?<!\w){re.escape(cusip_row.cusip)}(?!\w)', raw_13f[row.cusip_accession][int(row.cusip_line) - 1])
        qc['raw_ticker_and_cusip_matches'] += 1
        prices = closes[row.provider_ticker]
        warmup = prices.reindex(calendar.loc[row.first_warmup_bar:row.signal_date].index)
        assert len(warmup) == 253 and warmup.adj_close.gt(0).all()
        assert warmup.no_trade.isna().all() and warmup.source.isin(settings['candidate_price_sources']).all()
        path = warmup.adj_close.to_numpy()
        changes = np.diff(np.log(path))
        reference = [np.expm1(changes[-lag:].sum()) for lag in (21, 63, 126, 252)]
        reference.extend(np.std(np.expm1(changes[-lag:]), ddof=1) * np.sqrt(252) for lag in (21, 63))
        reference.append(path[-1] / np.max(path[1:]) - 1)
        np.testing.assert_allclose([getattr(row, name) for name in frozen.FEATURES], reference, rtol=1e-10, atol=1e-13)
        qc['recomputed_price_features'] += len(reference)
        dates = pd.to_datetime(row.anchor_dates.split('|'))
        nominal = np.array([float(value) for value in row.anchor_nominal_prices.split('|')])
        reference_anchor = prices.loc[dates, 'close'].to_numpy() / nominal
        assert dates.min() <= row.first_warmup_bar and len(dates) >= 2
        assert np.max(np.abs(reference_anchor[1:] / reference_anchor[0] - 1)) <= settings['matching_relative_tolerance']
        qc['verified_anchor_scales'] += 1
        outcome = outcomes.loc[(row.signal_date, row.security_id)]
        deadline = month_ends[month_ends.get_loc(row.signal_date) + 1]
        assert outcome.label_end_date == deadline
        if pd.notna(outcome.provider_adjusted_return_proxy):
            path = prices.reindex(calendar.loc[row.signal_date:deadline].index)
            assert path.no_trade.isna().all() and path.adj_close.gt(0).all()
            assert path.source.isin(settings['candidate_price_sources']).all() and path.source.nunique() == 1
            np.testing.assert_allclose(outcome.provider_adjusted_return_proxy, path.adj_close.iat[-1] / path.adj_close.iat[0] - 1)
            qc['verified_observed_conditional_proxies'] += 1
        else:
            assert outcome.status != 'observed_archive_proxy'
            qc['confirmed_unfilled_unknown_proxies'] += 1
        if row.signal_date.year == 2000 and row.signal_date.month <= 2 and len(rows) < 16:
            rows.append({'signal_date': str(row.signal_date.date()), 'security_id': row.security_id,
                         'ticker': row.ticker, 'provider_ticker': row.provider_ticker,
                         'prospectus_accession': row.ticker_accession, 'prospectus_line': int(row.ticker_line),
                         '13f_accession': row.cusip_accession, '13f_line': int(row.cusip_line),
                         'valuation_anchor_dates': row.anchor_dates, 'valuation_anchor_prices_usd': row.anchor_nominal_prices,
                         'endpoint_status': outcome.status})
    baseline = pd.read_csv(ROOT / 'research/stages/s02/final/coverage_2000_2025.csv', usecols=['signal_date', 'admitted']).set_index('signal_date')
    followup = pd.read_csv(ROOT / 'research/stages/s02/followup/coverage_by_signal.csv').set_index('signal_date')
    supplement = pd.read_csv(OUT / 'pass2/coverage.csv').set_index('signal_date')
    baseline['13f_additions'] = followup.added_on_zero_baseline_dates.reindex(baseline.index, fill_value=0)
    baseline['prospectus_additions'] = (supplement.added_admissions + supplement.pass2_admissions).reindex(baseline.index, fill_value=0)
    baseline['combined_admissions'] = baseline.admitted + baseline['13f_additions'] + baseline.prospectus_additions
    assert len(baseline) == 312
    assert baseline.prospectus_additions.sum() == reports[1]['metrics']['total_new_admissions']
    empty = baseline.loc[baseline.combined_admissions.eq(0)].index.tolist()
    baseline.to_csv(OUT / 'coverage_312.csv')
    pd.DataFrame(rows).to_csv(OUT / 'examples_jan_feb_2000.csv', index=False)
    result = {'independent_analytical_admissions_checked': len(admission), **qc,
              'all_dates_checked': len(baseline), 'combined_analytical_rows': int(baseline.combined_admissions.sum()),
              'wide_dates_minimum_200': int(baseline.combined_admissions.ge(200).sum()),
              'empty_dates_remaining': empty, 'last_endpoint_checked': str(month_ends[-1].date()), 'model_fits': 0,
              'inputs': {name: digest(ROOT / name) for name in (
                  'research/stages/s02/final/coverage_2000_2025.csv', 'research/stages/s02/followup/coverage_by_signal.csv',
                  'research/stages/s02/followup/local/13f_stock_rows.parquet',
                  'research/stages/s02/secondpass/pass1/run.json', 'research/stages/s02/secondpass/pass2/run.json',
                  'tools/s02_secondpass/verify.py')},
              'outputs': {name: digest(OUT / name) for name in ('coverage_312.csv', 'examples_jan_feb_2000.csv')}}
    json_file(OUT / 'verification.json', result)
    print({key: value for key, value in result.items() if key not in ('inputs', 'outputs')})


if __name__ == '__main__':
    main()
