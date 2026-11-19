"""Verify the portable data release and count support on common dated keys."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation.s02_panel import FEATURES
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


BASE = ROOT / 'research/data_foundation'
KEY = ['signal_date', 'security_id']
DEV_END = pd.Timestamp('2021-12-31')
CFO = 'reported_operating_cashflow_total_to_assets_end'


def keyed(path, fields=()):
    frame = pd.read_parquet(path, columns=[*KEY, *fields])
    frame['signal_date'] = pd.to_datetime(frame.signal_date)
    return frame.set_index(KEY, verify_integrity=True).sort_index()


def continuous(frame, field, minimum_width=200):
    good = frame[field].ge(minimum_width)
    groups = [group for _, group in frame.loc[good].groupby(good.ne(good.shift()).cumsum())]
    longest = max(groups, key=len) if groups else None
    if longest is None:
        return {'qualifying_months': 0, 'longest_months': 0}
    return {'qualifying_months': int(good.sum()), 'longest_months': len(longest),
            'start': str(longest.index.min().date()), 'end': str(longest.index.max().date()),
            'min_width': int(longest[field].min()), 'max_width': int(longest[field].max())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Check existing hashes and coverage without writing')
    args = parser.parse_args()
    admission_file = BASE / 's02/admissions.parquet'
    prices_file = BASE / 's02/price_features.parquet'
    analysis_file = BASE / 's02/development_outcomes.parquet'
    fundamentals_file = BASE / 's03/features_development.parquet'
    accounting_evidence = BASE / 's03/provenance_development.parquet'
    candidate_file = BASE / 's04/scheduled_close_candidates.parquet'
    holder_file = BASE / 's04/development_holder_labels.parquet'

    admissions = keyed(admission_file, ('membership_accession', 'membership_available_at_utc', 'signal_at_utc'))
    prices = keyed(prices_file, FEATURES)
    analysis = keyed(analysis_file, ('provider_adjusted_return_proxy', 'label_end_date'))
    fundamentals = keyed(fundamentals_file, (*FEATURES, CFO))
    filings = keyed(accounting_evidence, (CFO, 'fundamental_status', 'source_filed',
                    'available_date', 'period_end', 'numerator', 'denominator', 'source_sha256'))
    next_close = keyed(candidate_file, ('event_candidate',))
    holder = keyed(holder_file, ('gross_holder_return_before_costs', 'end'))

    assert admissions.membership_accession.notna().all()
    assert pd.to_datetime(admissions.membership_available_at_utc, utc=True).le(
        pd.to_datetime(admissions.signal_at_utc, utc=True)).all()
    assert admissions.index.get_level_values('signal_date').to_period('M').unique().equals(
        pd.period_range('2000-01', '2025-12', freq='M'))
    assert prices.index.equals(analysis.index)
    assert not prices.index.difference(admissions.index).size
    pd.testing.assert_frame_equal(prices, fundamentals[FEATURES], check_exact=True)
    pd.testing.assert_series_equal(filings[CFO], fundamentals[CFO], check_exact=True)
    observed = filings.loc[filings[CFO].notna()]
    assert observed.fundamental_status.eq('observed').all()
    assert observed.source_sha256.str.fullmatch(r'[0-9a-f]{64}').all()
    filed = pd.to_datetime(observed.source_filed)
    available = pd.to_datetime(observed.available_date)
    period_end = pd.to_datetime(observed.period_end)
    signal_day = observed.index.get_level_values('signal_date')
    assert available.eq(filed + pd.Timedelta(days=1)).all()
    assert available.le(signal_day).all() and period_end.le(filed).all()
    assert (signal_day - period_end).dt.days.between(0, 550).all()
    denominator = pd.to_numeric(observed.denominator)
    assert denominator.gt(0).all()
    np.testing.assert_allclose(pd.to_numeric(observed.numerator) / denominator, observed[CFO], rtol=1e-13, atol=1e-14)
    for data in (prices, analysis, fundamentals, next_close, holder):
        assert data.index.get_level_values('signal_date').max() <= DEV_END
    assert pd.to_datetime(analysis.loc[analysis.provider_adjusted_return_proxy.notna(), 'label_end_date']).le(DEV_END).all()
    assert pd.to_datetime(holder.loc[holder.gross_holder_return_before_costs.notna(), 'end']).le(DEV_END).all()
    assert next_close.index.difference(holder.index).empty
    assert {'provider_adjusted_return_proxy', 'gross_holder_return_before_costs'}.isdisjoint(
        pd.read_parquet(fundamentals_file).columns)
    assert load_json(BASE / 's02/verification.json')['passed']

    matched = admissions.index.to_frame(index=False).set_index(KEY)
    matched['admission'] = True
    matched['price_features'] = matched.index.isin(prices.index)
    matched['price_proxy_observed'] = matched.index.isin(analysis.index[analysis.provider_adjusted_return_proxy.notna()])
    matched['cfo_assets_available'] = matched.index.isin(fundamentals.index[fundamentals[CFO].notna()])
    matched['next_close_candidate'] = matched.index.isin(next_close.index[next_close.event_candidate])
    matched['holder_outcome_observed'] = matched.index.isin(holder.index[holder.gross_holder_return_before_costs.notna()])
    matched['prices_and_cfo_assets'] = matched.price_features & matched.cfo_assets_available
    matched['prices_cfo_and_observed_proxy'] = matched.prices_and_cfo_assets & matched.price_proxy_observed
    matched['prices_and_reference_candidate'] = matched.price_features & matched.next_close_candidate
    matched['prices_cfo_and_reference_candidate'] = matched.prices_and_cfo_assets & matched.next_close_candidate
    matched['prices_cfo_and_holder_outcome'] = matched.prices_and_cfo_assets & matched.holder_outcome_observed
    months = matched.groupby(level='signal_date').sum().astype('Int64')
    assert (months.loc[months.index > DEV_END].drop(columns='admission').sum() == 0).all()
    months.loc[months.index > DEV_END, months.columns != 'admission'] = pd.NA

    development = months.loc[months.index <= DEV_END]
    periods = {'2000-2002': ('2000-01', '2002-12'), '2007-2009': ('2007-07', '2009-06'),
               '2010-2021': ('2010-07', '2021-12'), '2014-2021': ('2014-01', '2021-12'),
               '2020': ('2020-01', '2020-12'), '2022-2025': ('2022-01', '2025-12')}
    episode_rows = []
    for name, (start, end) in periods.items():
        interval = months.loc[start:end]
        for field in interval.columns:
            values = interval[field].dropna()
            if values.empty:
                continue
            episode_rows.append({'period': name, 'layer': field, 'rows': int(values.sum()),
                                 'months_with_rows': int(values.gt(0).sum()), 'min_width': int(values.min()),
                                 'max_width': int(values.max()), 'months_at_least_200': int(values.ge(200).sum())})
    continuities = [{'layer': field, 'threshold': width, **continuous(development, field, width)}
                    for field in development.columns for width in (50, 100, 150, 200, 250, 300)]
    reports = {'coverage_by_month.csv': months.to_csv(),
               'coverage_by_period.csv': pd.DataFrame(episode_rows).to_csv(index=False),
               'coverage_continuity.csv': pd.DataFrame(continuities).convert_dtypes().to_csv(index=False)}
    for name, report in reports.items():
        path = BASE / name
        if args.check:
            assert path.read_text(encoding='utf-8') == report.replace('\r\n', '\n'), name
        else:
            path.write_text(report.replace('\r\n', '\n'), encoding='utf-8', newline='\n')
    checked = [admission_file, prices_file, analysis_file, fundamentals_file, accounting_evidence, candidate_file, holder_file,
               BASE / 's02_daily/development_warmup_closes.parquet', BASE / 's02_daily/development_signal_windows.parquet',
               BASE / 's04/development_daily_paths.parquet', BASE / 's04/development_path_events.parquet',
               BASE / 's04/cta_all_verification.json']
    summary = {'release_scope': 'separate analytical, as-of accounting and conditional close research inputs',
               'master_calendar_months': len(months), 'distinct_admitted_issues': admissions.index.get_level_values('security_id').nunique(),
               'development_rows': {name: int(value) for name, value in development.sum().items()},
               'admission_rows_total': len(admissions), 'reserved_admissions_only': int(months.loc['2022-01':, 'admission'].sum()),
               'development_cfo_rows_outside_s02': int(fundamentals.index.difference(prices.index).size),
               'price_rows_without_s03_key': int(prices.index.difference(fundamentals.index).size),
               'continuous_support_at_200_per_month': {field: continuous(development, field) for field in development},
               'no_reserved_model_inputs_or_labels_in_release': True,
               'strict_execution_coverage_created': 0, 'inputs': [file_info(path) for path in checked],
               'outputs': [file_info(BASE / name) for name in reports],
               'code': file_info(Path(__file__))}
    if args.check:
        assert load_json(BASE / 'manifest.json') == summary, 'Release metadata or file hashes have changed'
    else:
        save_json(BASE / 'manifest.json', summary)
    print({key: value for key, value in summary.items() if key in (
        'admission_rows_total', 'development_rows', 'development_cfo_rows_outside_s02', 'price_rows_without_s03_key')})


if __name__ == '__main__':
    main()
