"""Independently reread and verify the pre-fit fresh feature view."""
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'data/first_research_us/fundamental_inputs'


def read_rows(path):
    with path.open(newline='', encoding='utf8') as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    source_path = OUT / 'monthly_features.csv'
    fresh_path = OUT / 'monthly_features_fresh.csv'
    source_fields, source = read_rows(source_path)
    fresh_fields, fresh = read_rows(fresh_path)
    expected = [row for row in source if int(row['f_reporting_age_days']) <= 550]
    checks = {
        'fresh_exactly_equals_ordered_source_subset': fresh == expected,
        'fields_unchanged': source_fields == fresh_fields,
        'all_ages_between_0_and_550': all(0 <= int(row['f_reporting_age_days']) <= 550 for row in fresh),
        'all_source_filed_before_signal': all(row['source_filed'] < row['signal_date'] for row in fresh),
        'all_feature_floor_before_or_on_signal': all(row['feature_available_at'] <= row['signal_date'] for row in fresh),
        'all_source_and_signals_pre2022': all(max(row['source_filed'], row['period_end'], row['signal_date']) < '2022-01-01' for row in fresh),
        'unique_instrument_signal': len({(row['instrument_id'], row['signal_date']) for row in fresh}) == len(fresh),
    }
    if not all(checks.values()):
        raise ValueError('Freshness verification failed: ' + str(checks))
    result = {
        'status': 'passed', 'checks': checks, 'rows': len(fresh),
        'source_sha256': digest(source_path), 'fresh_sha256': digest(fresh_path),
        'code_sha256': digest(Path(__file__)), 'models_fitted': False,
    }
    (OUT / 'freshness_independent_checks.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
