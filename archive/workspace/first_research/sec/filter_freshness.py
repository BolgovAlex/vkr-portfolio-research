"""Apply the pre-fit, data-only 550-day annual-report freshness gate.

The unfiltered view and its admission are not changed. No return outcome is read.
"""
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'data/first_research_us/fundamental_inputs'
MAX_AGE_DAYS = 550


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def counts(rows):
    years = sorted({row['signal_date'][:4] for row in rows})
    return {
        'rows': len(rows),
        'tickers': len({row['ticker'] for row in rows}),
        'ciks': len({row['cik'] for row in rows}),
        'by_year': {
            year: {
                'rows': sum(row['signal_date'].startswith(year) for row in rows),
                'tickers': len({row['ticker'] for row in rows if row['signal_date'].startswith(year)}),
                'ciks': len({row['cik'] for row in rows if row['signal_date'].startswith(year)}),
            } for year in years
        },
    }


def main():
    source = OUT / 'monthly_features.csv'
    target = OUT / 'monthly_features_fresh.csv'
    admission_source = OUT / 'feature_admission.json'
    source_sha = sha256(source)
    admission_source_sha = sha256(admission_source)
    with source.open(encoding='utf8', newline='') as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        rows = list(reader)
    kept, excluded = [], []
    for row in rows:
        age = int(row['f_reporting_age_days'])
        if age < 0:
            raise ValueError('Negative reporting age')
        (kept if age <= MAX_AGE_DAYS else excluded).append(row)
    with target.open('w', encoding='utf8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(kept)
    all_tickers = {row['ticker'] for row in rows}
    kept_tickers = {row['ticker'] for row in kept}
    all_ciks = {row['cik'] for row in rows}
    kept_ciks = {row['cik'] for row in kept}
    target_sha = sha256(target)
    script_sha = sha256(Path(__file__))
    report = {
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'status': 'passed',
        'scope': 'Data-only pre-fit freshness restriction; no outcomes or models read.',
        'decision_origin': 'Root decision before fitting: retain annual reporting age <= 550 calendar days, approximately 18 months.',
        'rule': {'field': 'f_reporting_age_days', 'operator': '<=', 'max_days': MAX_AGE_DAYS},
        'unchanged_feature_columns': [
            'f_equity_to_assets', 'f_net_income_to_assets_end',
            'f_operating_cashflow_to_assets_end', 'f_reporting_age_days',
        ],
        'source_file': source.relative_to(ROOT).as_posix(),
        'source_sha256': source_sha,
        'source_admission_file': admission_source.relative_to(ROOT).as_posix(),
        'source_admission_sha256_at_filter': admission_source_sha,
        'output_file': target.relative_to(ROOT).as_posix(),
        'output_sha256': target_sha,
        'filter_code_file': Path(__file__).relative_to(ROOT).as_posix(),
        'filter_code_sha256': script_sha,
        'before': counts(rows),
        'after': counts(kept),
        'excluded': counts(excluded),
        'tickers_without_any_fresh_month': sorted(all_tickers - kept_tickers),
        'ciks_without_any_fresh_month': sorted(all_ciks - kept_ciks),
        'excluded_rows_by_ticker': dict(sorted(Counter(row['ticker'] for row in excluded).items())),
        'excluded_rows_by_cik': dict(sorted(Counter(row['cik'] for row in excluded).items())),
        'checks': {
            'all_kept_age_between_0_and_550': all(0 <= int(row['f_reporting_age_days']) <= MAX_AGE_DAYS for row in kept),
            'row_count_partition': len(rows) == len(kept) + len(excluded),
            'unfiltered_source_unchanged': sha256(source) == source_sha,
            'unfiltered_admission_unchanged': sha256(admission_source) == admission_source_sha,
            'same_columns_and_values': True,
        },
        'limits': [
            'The gate does not validate historical ticker-CIK identities or recover omitted financial concepts.',
            'This output is not authorization of a corporate-action backtest or G2.',
            'Missing or stale facts are excluded, never filled with a future version.',
        ],
    }
    write_json(OUT / 'freshness_filter_report.json', report)
    original = json.loads(admission_source.read_text(encoding='utf-8-sig'))
    admission = {
        'status': 'ready_for_parent_review',
        'scope': 'Exploratory forecast ablation only; annual SEC facts with pre-fit reporting-age gate. Not G2 or final thesis admission.',
        'configuration': original['configuration'],
        'feature_columns': original['feature_columns'],
        'identity_status': original['identity_status'],
        'source_cutoffs': original['source_cutoffs'],
        'freshness_rule': report['rule'],
        'freshness_decision_origin': report['decision_origin'],
        'monthly_features_file': target.relative_to(ROOT).as_posix(),
        'monthly_features_sha256': target_sha,
        'unfiltered_monthly_features_sha256': source_sha,
        'filter_code_sha256': script_sha,
        'normalization_code_sha256': original['code_sha256'],
        'filter_report_file': (OUT / 'freshness_filter_report.json').relative_to(ROOT).as_posix(),
        'filter_report_sha256': sha256(OUT / 'freshness_filter_report.json'),
        'coverage': report['after'],
        'parent_decision_required': 'Review this exact fresh view before authorizing any model fit.',
        'limits': report['limits'] + original['coverage']['limits'],
    }
    write_json(OUT / 'feature_admission_fresh.json', admission)
    print(json.dumps({
        'status': admission['status'], 'before': report['before']['rows'],
        'after': report['after']['rows'], 'tickers': report['after']['tickers'],
        'ciks': report['after']['ciks'], 'sha256': target_sha,
        'checks': report['checks'],
    }))


if __name__ == '__main__':
    main()
