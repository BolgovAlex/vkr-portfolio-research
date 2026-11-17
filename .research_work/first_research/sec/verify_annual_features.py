"""Check annual source provenance, arithmetic and date availability, without fitting."""
from pathlib import Path
from decimal import Decimal
from collections import Counter
import csv
import gzip
import hashlib
import json

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'data/first_research_us/fundamental_inputs'


def main():
    with gzip.open(OUT / 'annual_cohorts_pre2022.csv.gz', 'rt', encoding='utf8', newline='') as stream:
        cohorts = list(csv.DictReader(stream))
    monthly = list(csv.DictReader((OUT / 'monthly_features.csv').open(encoding='utf8', newline='')))
    by_key = {(x['cik'], x['accn'], x['period_start'], x['period_end']): x for x in cohorts}
    seen, failures = set(), []
    for row in monthly:
        key = row['instrument_id'], row['signal_date']
        if key in seen:
            failures.append('duplicate monthly identity/date')
        seen.add(key)
        if not (row['source_filed'] < row['signal_date'] and row['feature_available_at'] <= row['signal_date'] and row['period_end'] < row['signal_date'] < '2022-01-01'):
            failures.append('unavailable/future source in monthly row')
        cohort = by_key[(row['cik'], row['accn'], row['period_start'], row['period_end'])]
        for name in ['f_equity_to_assets', 'f_net_income_to_assets_end', 'f_operating_cashflow_to_assets_end']:
            if row[name] != cohort[name]:
                failures.append('monthly value differs from its accession cohort')
        if row['ticker'] in {'FB', 'CTRA'}:
            failures.append('hard identity exclusion present')
    apple = [x for x in cohorts if x['cik'] == '0000320193' and x['accn'] == '0000320193-20-000096' and x['period_end'] == '2020-09-26']
    assert len(apple) == 1
    a = apple[0]
    expected = {'assets': '323888000000', 'equity': '65339000000', 'net_income': '57411000000', 'operating_cashflow': '80674000000'}
    assert all(a[k] == v for k, v in expected.items())
    ratios = {'f_equity_to_assets': Decimal('65339000000') / Decimal('323888000000'),
              'f_net_income_to_assets_end': Decimal('57411000000') / Decimal('323888000000'),
              'f_operating_cashflow_to_assets_end': Decimal('80674000000') / Decimal('323888000000')}
    assert all(Decimal(a[k]) == v for k, v in ratios.items())
    sample = {x['signal_date']: x for x in monthly if x['ticker'] == 'AAPL' and x['signal_date'] in ['2020-10-30', '2020-11-30']}
    assert sample['2020-10-30']['period_end'] < '2020-09-26'
    assert sample['2020-11-30']['period_end'] == '2020-09-26'
    assert not failures, failures[:5]
    report = {'status': 'passed', 'scope': 'Source/normalization/date checks only, not historical identity or backtest admission',
              'monthly_rows': len(monthly), 'monthly_symbols': len({x['ticker'] for x in monthly}),
              'monthly_ciks': len({x['cik'] for x in monthly}), 'annual_cohorts': len(cohorts),
              'checks': {'unique_instrument_month': True, 'source_filed_strictly_before_signal': True,
                         'availability_floor_before_or_on_signal': True, 'source_cohort_values_match': True,
                         'no_post2021_signal': True, 'hard_identity_exclusions': True,
                         'apple_2020_raw_amounts_and_ratios': True, 'apple_same_day_report_excluded': True},
              'manual_apple_case': {'source_accn': a['accn'], 'source_filed': a['source_filed'],
                                    'period_end': a['period_end'], 'amounts_USD': expected,
                                    'ratios': {k: str(v) for k, v in ratios.items()},
                                    '2020-10-30_used_period': sample['2020-10-30']['period_end'],
                                    '2020-11-30_used_period': sample['2020-11-30']['period_end']},
              'unresolved': ['Historical ticker-CIK linkage is provisional.', 'Date-only availability convention is not exact intraday publication.',
                             'No price basis or corporate-action backtest admission granted.']}
    (OUT / 'feature_checks.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k not in ['manual_apple_case']}, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
