"""Streaming structural checks of the admitted, pre-2022 analytical panel."""
from pathlib import Path
from collections import Counter
import csv
import gzip
import hashlib
import json
import math

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'data/first_research_us/price_inputs'
REVIEW = {'FB', 'ABC', 'ANTM', 'VIAC', 'WLTW', 'PKI', 'BF.B', 'BRK.B', 'CTRA'}
HARD_EXCLUSIONS = {'CTRA', 'FB'}


def main():
    path = OUT / 'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf8'))
    for item in manifest['instruments']:
        item['needs_named_identity_review'] = item['ticker'] in REVIEW
        item['research_exclusion_reason'] = (
            'Source/identity discontinuities require manual resolution; retain raw rows and exclude whole series from first forecast'
            if item['ticker'] == 'CTRA'
            else 'Named historical ticker/class/alias review required before exploratory forecast'
            if item['ticker'] in REVIEW else None)
    manifest['named_review_symbols'] = sorted(REVIEW)
    manifest['forecast_admission_file'] = 'price_admission.json'
    manifest['forecast_excluded_tickers'] = sorted(HARD_EXCLUSIONS)
    manifest['analytic_forecast_exclusion_policy'] = 'Use price_admission.excluded_tickers as the hard exclusion list. needs_named_identity_review is a soft flag for historical/fundamental joins, not an automatic price-only exclusion. No selective deletion of large losses.'
    panel = OUT / manifest['data_file']
    h = hashlib.sha256()
    with panel.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    assert h.hexdigest() == manifest['panel_sha256']
    last = {}
    counts, sources = Counter(), Counter()
    first_day, last_day, total = '9999-12-31', '0000-01-01', 0
    with gzip.open(panel, 'rt', encoding='utf8', newline='') as stream:
        for row in csv.DictReader(stream):
            day, ticker = row['date'], row['ticker']
            assert '2007-01-01' <= day <= '2021-12-31'
            assert row['instrument_id'] == 'research_symbol:' + ticker
            assert ticker not in last or day > last[ticker], (ticker, day)
            value = float(row['adjclose'])
            assert math.isfinite(value) and value > 0
            last[ticker] = day;counts[ticker] += 1;sources[row['source']] += 1;total += 1
            first_day, last_day = min(first_day, day), max(last_day, day)
    assert total == manifest['daily_rows'] and len(counts) == manifest['available_symbols']
    for item in manifest['instruments']:
        assert counts[item['ticker']] == item['rows']
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    # Mirror the named quarantine into the compact coverage table as well.
    coverage = list(csv.DictReader((OUT / 'coverage_by_ticker.csv').open(encoding='utf8', newline='')))
    for row in coverage:row['named_identity_review'] = str(row['ticker'] in REVIEW)
    with (OUT / 'coverage_by_ticker.csv').open('w', encoding='utf8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(coverage[0]));writer.writeheader();writer.writerows(coverage)
    result = {'status': 'passed', 'daily_rows': total, 'available_symbols': len(counts),
              'first_date': first_day, 'last_date': last_day, 'source_rows': dict(sources),
              'no_post2021_rows': True, 'unique_sorted_symbol_date_keys': True,
              'positive_finite_adjclose': True, 'panel_sha256': h.hexdigest(),
              'named_review_available_symbols': sorted(REVIEW.intersection(counts)),
              'hard_forecast_excluded_symbols': sorted(HARD_EXCLUSIONS),
              'forecast_eligible_after_hard_exclusions': len(set(counts) - HARD_EXCLUSIONS),
              'market_price_correctness_independently_verified': False,
              'scope': 'Structural verification plus explicit source-series quarantine, not nominal execution/event admission'}
    (OUT / 'structural_verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
