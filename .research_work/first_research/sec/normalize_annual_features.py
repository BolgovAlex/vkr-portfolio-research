"""Build dated annual fact cohorts and a monthly research feature view.

Only source filing versions filed before 2022 are used. This is an exploratory
issuer-data join, not approval of historical ticker/security identities.
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import date, timedelta, datetime, timezone
from decimal import Decimal
import argparse
import csv
import gzip
import hashlib
import io
import json

ROOT = Path(__file__).resolve().parents[3]
WORK = Path(__file__).resolve().parent
OUT = ROOT / 'data/first_research_us/fundamental_inputs'
RAW = OUT / 'raw_sec'
TAGS = {
    'Assets': 'assets',
    'StockholdersEquity': 'equity',
    'NetIncomeLoss': 'net_income',
    'NetCashProvidedByUsedInOperatingActivities': 'operating_cashflow',
}
CONFIG = {
    'name': 'annual_same_accession_four_features_v1',
    'forms': ['10-K', '10-K/A'], 'taxonomy': 'us-gaap', 'currency': 'USD',
    'tags': TAGS, 'min_annual_duration_days': 330, 'max_annual_duration_days': 400,
    'minimum_period_end': '2005-01-01', 'maximum_filed_exclusive': '2022-01-01',
    'maximum_period_end_exclusive': '2022-01-01',
    'coherence': 'All four source concepts use the same CIK/accession/period_end/USD; NI/CFO also use identical annual period_start.',
    'revision_policy': 'Use the most recent period_end first, then latest available filed-date version; unresolved same-day conflicting accession cohorts are excluded.',
    'availability_policy': 'filed date + one calendar day, with source_filed strictly before the monthly signal_date; no exact intraday acceptance time claimed.',
    'features': {
        'f_equity_to_assets': 'StockholdersEquity / Assets at period_end',
        'f_net_income_to_assets_end': 'annual NetIncomeLoss / Assets at period_end; not average-assets ROA',
        'f_operating_cashflow_to_assets_end': 'annual CFO / Assets at period_end',
        'f_reporting_age_days': 'signal_date - source period_end in calendar days',
    },
    'negative_values': 'Negative equity, net income and CFO are retained; the Assets denominator must be positive.',
    'identity_policy': 'Current ticker-CIK candidates remain provisional; classes are not treated as separate issuers.',
    'not_used': ['market capitalization', 'shares outstanding', 'E/P', 'B/P', 'future-filed restatements'],
}


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def gzip_csv(path, rows, fields):
    with path.open('wb') as raw:
        with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding='utf8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)


def number(value):
    if isinstance(value, bool):
        raise ValueError('Boolean fact')
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError('Nonfinite fact')
    return result


def available_months(path):
    latest = {}
    with gzip.open(path, 'rt', encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        for row in reader:
            day = row.get('date', row.get('Date'))
            if day and '2007-01-01' <= day < '2022-01-01':
                month = day[:7]
                latest[month] = max(latest.get(month, day), day)
    return sorted(latest.values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--partial', action='store_true')
    args = parser.parse_args()
    prefix = 'partial_' if args.partial else ''
    mappings = list(csv.DictReader((OUT / 'issuer_mapping_candidates.csv').open(encoding='utf8', newline='')))
    by_cik = defaultdict(list)
    for row in mappings:
        if row['cik']:
            by_cik[row['cik']].append(row)
    source_records = []
    for path in sorted(RAW.rglob('*.meta.json')):
        try:
            rec = json.loads(path.read_text(encoding='utf-8-sig'))
        except Exception:
            continue
        source_records.append(rec)
    complete = len(source_records) == int(json.loads((OUT / 'collection_plan.json').read_text(encoding='utf8'))['request_targets'])
    if not complete and not args.partial:
        raise RuntimeError('Collection still incomplete; use --partial for a non-training audit')
    sources = {(r['cik'], r['kind']): r for r in source_records}
    facts, cohorts, coverage, diagnostics = [], [], [], Counter()
    source_manifest = []
    for cik, symbol_rows in sorted(by_cik.items()):
        record = sources.get((cik, 'companyfacts'))
        submission_record = sources.get((cik, 'submissions'))
        row_coverage = {'cik': cik, 'tickers': '|'.join(x['ticker'] for x in symbol_rows),
                        'mapping_status': 'current_mapping_unverified_historically',
                        'companyfacts_http_status': record.get('http_status') if record else None,
                        'submissions_http_status': submission_record.get('http_status') if submission_record else None}
        if not record or record.get('http_status') != 200:
            row_coverage['status'] = 'companyfacts_not_available'
            coverage.append(row_coverage)
            continue
        path = RAW / 'companyfacts' / f'CIK{cik}.json'
        data = json.loads(path.read_text(encoding='utf8'), parse_float=Decimal)
        if int(data.get('cik', -1)) != int(cik):
            row_coverage['status'] = 'response_cik_mismatch'
            coverage.append(row_coverage)
            continue
        same_cik_tickers = None
        if submission_record and submission_record.get('http_status') == 200:
            sub = json.loads((RAW / 'submissions' / f'CIK{cik}.json').read_text(encoding='utf8'))
            if int(sub.get('cik', -1)) != int(cik):
                row_coverage['status'] = 'submissions_cik_mismatch'
                coverage.append(row_coverage)
                continue
            same_cik_tickers = '|'.join(sub.get('tickers', []))
        row_coverage['sec_current_tickers'] = same_cik_tickers
        row_coverage['sec_entity_name'] = data.get('entityName')
        grouped = defaultdict(lambda: defaultdict(set))
        evidence = defaultdict(list)
        issuer_count = 0
        for tag, concept in TAGS.items():
            for point in data.get('facts', {}).get('us-gaap', {}).get(tag, {}).get('units', {}).get('USD', []):
                end, filed, form = point.get('end'), point.get('filed'), point.get('form')
                if not end or not filed or form not in CONFIG['forms']:
                    continue
                if not (CONFIG['minimum_period_end'] <= end < CONFIG['maximum_period_end_exclusive'] and filed < CONFIG['maximum_filed_exclusive']):
                    continue
                try:
                    val = number(point['val'])
                except (KeyError, ValueError, TypeError):
                    diagnostics['invalid_value'] += 1
                    continue
                start = point.get('start', '')
                if concept in ['net_income', 'operating_cashflow']:
                    if not start:
                        continue
                    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
                    if not CONFIG['min_annual_duration_days'] <= days <= CONFIG['max_annual_duration_days']:
                        diagnostics['nonannual_duration_excluded'] += 1
                        continue
                else:
                    if start:
                        diagnostics['instant_with_start_excluded'] += 1
                        continue
                accn = point.get('accn')
                if not accn:
                    continue
                fact = {'cik': cik, 'concept': concept, 'tag': tag, 'taxonomy': 'us-gaap', 'unit': 'USD',
                        'value': str(val), 'period_start': start, 'period_end': end, 'source_filed': filed,
                        'feature_available_date_floor': (date.fromisoformat(filed) + timedelta(days=1)).isoformat(),
                        'accn': accn, 'form': form, 'fy': point.get('fy'), 'fp': point.get('fp'),
                        'source_file': path.relative_to(ROOT).as_posix()}
                facts.append(fact)
                issuer_count += 1
                grouped[(accn, end)][(concept, start)].add(val)
                evidence[(accn, end)].append(fact)
        issuer_cohorts = []
        for (accn, end), cells in grouped.items():
            assets, equity = cells.get(('assets', '')), cells.get(('equity', ''))
            if not assets or not equity or len(assets) != 1 or len(equity) != 1:
                continue
            a, eq = next(iter(assets)), next(iter(equity))
            if a <= 0:
                diagnostics['nonpositive_assets'] += 1
                continue
            starts = {start for (concept, start) in cells if concept == 'net_income'}
            for start in sorted(starts):
                ni, cfo = cells.get(('net_income', start)), cells.get(('operating_cashflow', start))
                if not ni or not cfo or len(ni) != 1 or len(cfo) != 1:
                    continue
                used = [f for f in evidence[(accn, end)] if f['concept'] in ['assets', 'equity'] or f['period_start'] == start]
                filed = max(f['source_filed'] for f in used)
                cohort = {'cik': cik, 'accn': accn, 'period_start': start, 'period_end': end,
                          'source_filed': filed, 'feature_available_at': (date.fromisoformat(filed) + timedelta(days=1)).isoformat(),
                          'assets': str(a), 'equity': str(eq), 'net_income': str(next(iter(ni))),
                          'operating_cashflow': str(next(iter(cfo))),
                          'f_equity_to_assets': str(eq / a),
                          'f_net_income_to_assets_end': str(next(iter(ni)) / a),
                          'f_operating_cashflow_to_assets_end': str(next(iter(cfo)) / a),
                          'identity_status': 'current_mapping_unverified_historically',
                          'source_companyfacts_sha256': record['sha256']}
                issuer_cohorts.append(cohort)
        cohorts.extend(issuer_cohorts)
        row_coverage.update({'status': 'annual_cohorts_available' if issuer_cohorts else 'no_complete_annual_cohort',
                             'normalized_annual_fact_rows': issuer_count, 'annual_cohorts': len(issuer_cohorts),
                             'first_period_end': min((x['period_end'] for x in issuer_cohorts), default=None),
                             'last_period_end': max((x['period_end'] for x in issuer_cohorts), default=None)})
        coverage.append(row_coverage)
        source_manifest.append({'cik': cik, 'raw_path': path.relative_to(ROOT).as_posix(), 'url': record['url'],
                                'bytes': record['bytes'], 'sha256': record['sha256']})
    fact_fields = ['cik', 'concept', 'tag', 'taxonomy', 'unit', 'value', 'period_start', 'period_end', 'source_filed',
                   'feature_available_date_floor', 'accn', 'form', 'fy', 'fp', 'source_file']
    cohort_fields = ['cik', 'accn', 'period_start', 'period_end', 'source_filed', 'feature_available_at', 'assets', 'equity',
                     'net_income', 'operating_cashflow', 'f_equity_to_assets', 'f_net_income_to_assets_end',
                     'f_operating_cashflow_to_assets_end', 'identity_status', 'source_companyfacts_sha256']
    gzip_csv(OUT / f'{prefix}annual_facts_pre2022.csv.gz', facts, fact_fields)
    gzip_csv(OUT / f'{prefix}annual_cohorts_pre2022.csv.gz', cohorts, cohort_fields)
    price_path = ROOT / 'data/first_research_us/price_inputs/prices_daily.csv.gz'
    months = []
    monthly, same_day_conflicts = [], 0
    price_manifest_path = ROOT / 'data/first_research_us/price_inputs/manifest.json'
    named_identity_exclusions = set()
    named_identity_soft_review = set()
    if price_manifest_path.is_file():
        price_manifest = json.loads(price_manifest_path.read_text(encoding='utf-8-sig'))
        named_identity_soft_review = {x['ticker'] for x in price_manifest.get('instruments', []) if x.get('needs_named_identity_review')}
    price_admission_path = ROOT / 'data/first_research_us/price_inputs/price_admission.json'
    if price_admission_path.is_file():
        price_admission = json.loads(price_admission_path.read_text(encoding='utf-8-sig'))
        named_identity_exclusions = set(price_admission.get('excluded_tickers', []))
    if price_path.is_file() and not args.partial:
        months = available_months(price_path)
        by_issuer = defaultdict(list)
        for cohort in cohorts:
            by_issuer[cohort['cik']].append(cohort)
        for cik, company_cohorts in by_issuer.items():
            for signal in months:
                eligible = [x for x in company_cohorts if x['source_filed'] < signal and x['feature_available_at'] <= signal and x['period_end'] < signal]
                if not eligible:
                    continue
                best_end = max(x['period_end'] for x in eligible)
                eligible = [x for x in eligible if x['period_end'] == best_end]
                best_filed = max(x['source_filed'] for x in eligible)
                eligible = [x for x in eligible if x['source_filed'] == best_filed]
                vectors = {(x['period_start'], x['assets'], x['equity'], x['net_income'], x['operating_cashflow']) for x in eligible}
                if len(vectors) != 1:
                    same_day_conflicts += 1
                    continue
                chosen = sorted(eligible, key=lambda x: x['accn'])[-1]
                for symbol in by_cik[cik]:
                    if symbol['ticker'] in named_identity_exclusions:
                        continue
                    monthly.append({
                        'instrument_id': 'research_symbol:' + symbol['ticker'], 'ticker': symbol['ticker'], 'cik': cik,
                        'signal_date': signal, 'feature_available_at': chosen['feature_available_at'],
                        'f_equity_to_assets': chosen['f_equity_to_assets'],
                        'f_net_income_to_assets_end': chosen['f_net_income_to_assets_end'],
                        'f_operating_cashflow_to_assets_end': chosen['f_operating_cashflow_to_assets_end'],
                        'f_reporting_age_days': (date.fromisoformat(signal) - date.fromisoformat(chosen['period_end'])).days,
                        'accn': chosen['accn'], 'period_start': chosen['period_start'], 'period_end': chosen['period_end'],
                        'source_filed': chosen['source_filed'], 'identity_status': 'current_mapping_unverified_historically',
                        'named_identity_review': symbol['ticker'] in named_identity_soft_review,
                    })
        fields = ['instrument_id', 'ticker', 'cik', 'signal_date', 'feature_available_at', 'f_equity_to_assets',
                  'f_net_income_to_assets_end', 'f_operating_cashflow_to_assets_end', 'f_reporting_age_days',
                  'accn', 'period_start', 'period_end', 'source_filed', 'identity_status', 'named_identity_review']
        with (OUT / 'monthly_features.csv').open('w', encoding='utf8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(sorted(monthly, key=lambda x: (x['signal_date'], x['ticker'])))
    dump(OUT / f'{prefix}normalization_config.json', CONFIG)
    dump(OUT / f'{prefix}issuer_coverage.json', coverage)
    by_year = Counter(x['signal_date'][:4] for x in monthly)
    report = {'created_at_utc': datetime.now(timezone.utc).isoformat(), 'collection_complete': complete,
              'normalization_partial': args.partial, 'source_requests_recorded': len(source_records),
              'companyfacts_200': sum(r.get('http_status') == 200 and r['kind'] == 'companyfacts' for r in source_records),
              'submissions_200': sum(r.get('http_status') == 200 and r['kind'] == 'submissions' for r in source_records),
              'issuer_status_counts': dict(Counter(x['status'] for x in coverage)), 'normalized_fact_rows': len(facts),
              'annual_cohort_rows': len(cohorts), 'monthly_rows': len(monthly), 'monthly_rows_by_year': dict(by_year),
              'monthly_symbols': len({x['ticker'] for x in monthly}), 'monthly_issuers': len({x['cik'] for x in monthly}),
              'same_day_ambiguous_issuer_months_excluded': same_day_conflicts, 'diagnostics': dict(diagnostics),
              'named_identity_exclusions': sorted(named_identity_exclusions),
              'named_identity_soft_review': sorted(named_identity_soft_review - named_identity_exclusions),
              'sources': source_manifest,
              'limits': ['Current ticker-CIK linkage remains historically unverified.', 'Date-only filed availability convention, not exact intraday acceptance time.',
                         'No full historical universe or corporate-event admission.', 'No models trained or strategy outcomes measured.']}
    dump(OUT / f'{prefix}coverage_summary.json', report)
    if not args.partial:
        admission = {'status': 'ready_for_parent_review', 'scope': 'Exploratory annual-fundamental ablation, not G2 or historical security-master admission',
                     'configuration': CONFIG, 'feature_columns': list(CONFIG['features']),
                     'identity_status': 'current_mapping_unverified_historically',
                     'source_cutoffs': 'filed<2022-01-01; period_end<2022-01-01; filed strictly before each signal date',
                     'parent_decision_required': 'Decide whether provisional identity limitations permit the explicitly exploratory ablation.',
                     'monthly_features_available': bool(monthly), 'monthly_features_sha256': digest(OUT / 'monthly_features.csv') if monthly else None,
                     'code_sha256': digest(Path(__file__)), 'coverage': {k:v for k,v in report.items() if k not in ['sources']}}
        dump(OUT / 'feature_admission.json', admission)
    print(json.dumps({k:v for k,v in report.items() if k not in ['sources']}, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
