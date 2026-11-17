"""Create an exploratory ticker-series panel; no trading or fitting.

The 2021-12-31 selection is retrospective. Technical ticker keys are not a
validated point-in-time security master. Adjusted close is an analytical total
return proxy only; nominal execution prices/events have not been admitted.
"""
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone, date
import csv
import gzip
import hashlib
import io
import json
import math
import statistics
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT / 'data/first_research_us/price_inputs'
CACHE = HERE / 'cache'
START, END = '2007-01-01', '2021-12-31'
REVISION = 'bf9189c41527198897d1af3e17b1a0095279fc45'
ARCHIVE_URL = f'https://huggingface.co/datasets/Zihan1004/FNSPID/resolve/{REVISION}/Stock_price/full_history.zip'
ARCHIVE_SHA = '03da4fce7ebea90d5715ba3501773d410ae663b617027b338ef000a9955dab91'
FIELDS = ['instrument_id', 'ticker', 'date', 'open', 'high', 'low', 'close', 'adjclose', 'volume', 'source']
REVIEW = {'FB', 'ABC', 'ANTM', 'VIAC', 'WLTW', 'PKI', 'BF.B', 'BRK.B', 'CTRA'}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def numeric(value):
    if value is None or value == '':
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def canonical(value):
    number = numeric(value)
    return '' if number is None else format(number, '.17g')


def yahoo_rows(raw):
    parsed = json.loads(raw)
    result = parsed.get('chart', {}).get('result')
    if not result or len(result) != 1:
        return [], {'error': parsed.get('chart', {}).get('error', 'No single series')}
    series = result[0]
    meta = series.get('meta', {})
    q = series.get('indicators', {}).get('quote', [{}])[0]
    a = series.get('indicators', {}).get('adjclose', [{}])[0].get('adjclose', [])
    rows = []
    for i, stamp in enumerate(series.get('timestamp', [])):
        day = datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
        if not START <= day <= END:
            continue
        row = {name: (q.get(name) or [])[i] if i < len(q.get(name) or []) else None
               for name in ['open', 'high', 'low', 'close', 'volume']}
        row.update(date=day, adjclose=a[i] if i < len(a) else None)
        rows.append(row)
    return rows, {key: meta.get(key) for key in ['symbol', 'longName', 'shortName', 'currency', 'exchangeName', 'fullExchangeName', 'instrumentType', 'exchangeTimezoneName', 'firstTradeDate']}


def fnspid_rows(raw):
    rows = []
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        day = row.get('date', row.get('Date', ''))[:10]
        try:
            date.fromisoformat(day)
        except ValueError:
            continue
        if not START <= day <= END:
            continue
        row = {str(k).lower().strip(): v for k, v in row.items()}
        rows.append({'date': day, 'adjclose': row.get('adj close'),
                     **{name: row.get(name) for name in ['open', 'high', 'low', 'close', 'volume']}})
    return rows


def clean(rows):
    counters, by_day, conflicts = Counter(), {}, set()
    for row in rows:
        adj = numeric(row['adjclose'])
        if adj is None or adj <= 0:
            counters['rows_without_positive_finite_adjclose'] += 1
            continue
        normalized = {key: canonical(row.get(key)) for key in ['open', 'high', 'low', 'close', 'adjclose', 'volume']}
        normalized['date'] = row['date']
        if row['date'] in by_day:
            counters['duplicate_dates'] += 1
            if by_day[row['date']] != normalized:
                conflicts.add(row['date'])
        by_day[row['date']] = normalized
        for key in ['open', 'high', 'low', 'close']:
            if numeric(row.get(key)) is None or numeric(row[key]) <= 0:
                counters['bad_' + key] += 1
        if numeric(row.get('volume')) is None:
            counters['missing_volume'] += 1
        elif numeric(row['volume']) < 0:
            counters['negative_volume'] += 1
        elif numeric(row['volume']) == 0:
            counters['zero_volume'] += 1
        low, high = numeric(row.get('low')), numeric(row.get('high'))
        if low is not None and high is not None and low > high:
            counters['low_above_high'] += 1
    if conflicts:
        return [], dict(counters), sorted(conflicts)
    result = [by_day[key] for key in sorted(by_day)]
    extremes = []
    for previous, current in zip(result, result[1:]):
        gross = float(current['adjclose']) / float(previous['adjclose'])
        if gross < .2 or gross > 3:
            extremes.append({'date': current['date'], 'gross_ratio': gross})
    counters['extreme_adjclose_ratio_below_0.2_or_above_3'] = len(extremes)
    return result, dict(counters), extremes


def main():
    roster = list(csv.DictReader((OUT / 'universe_20211231.csv').open(encoding='utf8', newline='')))
    requests = json.loads((CACHE / 'yahoo_requests.json').read_text(encoding='utf-8-sig'))
    assert len(requests) == len(roster) and {r['ticker'] for r in requests} == {r['ticker'] for r in roster}, 'Complete request census required'
    archive_path = CACHE / 'full_history.zip'
    assert digest(archive_path) == ARCHIVE_SHA, 'FNSPID raw archive changed'
    records, quotes, failures = [], [], []
    with zipfile.ZipFile(archive_path) as archive:
        members = {Path(name).stem.upper(): name for name in archive.namelist() if name.lower().endswith('.csv')}
        for entry in roster:
            ticker = entry['ticker']
            key = 'research_symbol:' + ticker
            record = {'ticker': ticker, 'instrument_id': key,
                      'identity_status': 'ticker_only_not_historical_security_master',
                      'needs_named_identity_review': ticker in REVIEW,
                      'research_exclusion_reason': ('Named historical ticker/class/alias review required before exploratory forecast'
                                                    if ticker in REVIEW else None),
                      'selection_date': '2021-12-31', 'attempts': []}
            selected, selected_source = [], None
            raw_path = CACHE / 'yahoo' / (ticker + '.json')
            request_path = CACHE / 'yahoo' / (ticker + '.request.json')
            if request_path.exists():
                request = json.loads(request_path.read_text(encoding='utf-8-sig'))
                attempt = {k: request.get(k) for k in ['url', 'status', 'http_status', 'provider_symbol', 'downloaded_at_utc', 'bytes', 'sha256', 'error', 'initial_attempt', 'retry_number', 'response_error_details']}
                if (request['status'].startswith('downloaded') or request['status'].startswith('cached')) and raw_path.exists():
                    try:
                        rows, meta = yahoo_rows(raw_path.read_bytes())
                        attempt['quote_metadata'] = meta
                        if meta.get('currency') != 'USD':
                            attempt['admission_error'] = 'Currency is not confirmed USD'
                        elif meta.get('symbol', '').upper() != request['provider_symbol'].upper():
                            attempt['admission_error'] = 'Returned provider symbol does not match requested symbol'
                        else:
                            selected, quality, issues = clean(rows)
                            attempt.update(parsed_allowed_rows=len(selected), quality=quality, issues=issues)
                            if selected:
                                selected_source = 'yahoo_chart'
                                record['source'] = {'provider': 'Yahoo Finance chart', 'url': request['url'],
                                                    'raw_file': str(raw_path.relative_to(ROOT)).replace('\\', '/'),
                                                    'sha256': digest(raw_path), 'metadata': meta}
                    except Exception as exc:
                        attempt['parse_error'] = type(exc).__name__ + ': ' + str(exc)
                record['attempts'].append(attempt)
            if not selected and ticker.upper() in members:
                name = members[ticker.upper()]
                raw = archive.read(name)
                rows = fnspid_rows(raw)
                selected, quality, issues = clean(rows)
                attempt = {'source': 'FNSPID', 'archive_member': name, 'allowed_rows': len(selected),
                           'member_sha256': hashlib.sha256(raw).hexdigest(), 'quality': quality, 'issues': issues}
                record['attempts'].append(attempt)
                if selected:
                    selected_source = 'fnspid_fallback'
                    record['source'] = {'provider': 'FNSPID price archive', 'url': ARCHIVE_URL,
                                        'raw_archive': str(archive_path.relative_to(ROOT)).replace('\\', '/'),
                                        'archive_sha256': ARCHIVE_SHA, 'archive_member': name,
                                        'member_sha256': hashlib.sha256(raw).hexdigest(), 'currency': 'USD_assumption_for_US_universe_not_independently_confirmed'}
            if selected:
                record.update(status='available_for_analytic_research_only', rows=len(selected),
                              first_date=selected[0]['date'], last_date=selected[-1]['date'], source_kind=selected_source,
                              unique_months=len({x['date'][:7] for x in selected}))
                for row in selected:
                    quotes.append({'instrument_id': key, 'ticker': ticker, **row, 'source': selected_source})
            else:
                record.update(status='unavailable_or_quarantined', rows=0, first_date=None, last_date=None, source_kind=None)
                failures.append(record)
            records.append(record)
    panel = OUT / 'prices_daily.csv.gz'
    with panel.open('wb') as target:
        with gzip.GzipFile(fileobj=target, mode='wb', mtime=0, filename='') as compressed:
            with io.TextIOWrapper(compressed, encoding='utf8', newline='') as text:
                writer = csv.DictWriter(text, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(quotes)
    reference_days = {row['date'] for row in quotes if row['ticker'] == 'AAPL'}
    coverage = []
    by_ticker = Counter(row['ticker'] for row in quotes)
    for record in records:
        coverage.append({'ticker': record['ticker'], 'instrument_id': record['instrument_id'], 'status': record['status'],
                         'source': record['source_kind'], 'rows': record['rows'], 'first_date': record['first_date'],
                         'last_date': record['last_date'], 'months': record.get('unique_months', 0),
                         'fraction_of_aapl_reference_calendar': record['rows'] / len(reference_days) if reference_days else None,
                         'named_identity_review': record['needs_named_identity_review']})
    with (OUT / 'coverage_by_ticker.csv').open('w', encoding='utf8', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=list(coverage[0]));writer.writeheader();writer.writerows(coverage)
    monthly = defaultdict_counter(quotes)
    with (OUT / 'coverage_by_month.csv').open('w', encoding='utf8', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=['month', 'symbols', 'daily_rows']);writer.writeheader()
        for month in sorted(monthly):writer.writerow({'month': month, 'symbols': len(monthly[month]['symbols']), 'daily_rows': monthly[month]['rows']})
    manifest = {'created_on': '2026-11-17', 'status': 'completed_data_collection_and_descriptive_audit',
                'model_training_performed': False, 'market_backtest_admitted': False,
                'universe_file': 'universe_20211231.csv', 'data_file': 'prices_daily.csv.gz',
                'universe_size': len(roster), 'available_symbols': len(by_ticker), 'unavailable_symbols': len(failures),
                'daily_rows': len(quotes), 'allowed_start': START, 'allowed_end': END,
                'earliest_emitted_date': min(x['date'] for x in quotes), 'latest_emitted_date': max(x['date'] for x in quotes),
                'reference_calendar': {'ticker': 'AAPL', 'dates': len(reference_days), 'not_an_official_exchange_calendar': True},
                'source_counts': dict(Counter(x['source_kind'] for x in records if x['source_kind'])),
                'coverage_end_2021': sum(x['last_date'] == max(reference_days) for x in records if x['last_date']),
                'panel_bytes': panel.stat().st_size, 'panel_sha256': digest(panel),
                'source_archive': {'url': ARCHIVE_URL, 'bytes': archive_path.stat().st_size, 'sha256': ARCHIVE_SHA},
                'warnings': ['Fixed 2021-12-31 universe is retrospective; survival and selection bias are not removed.',
                             'research_symbol IDs are technical ticker keys, not verified permanent security IDs.',
                             'Adjusted close is analytical total-return proxy only; no dividends added and no trades simulated.',
                             'OHLC nominal/split basis and corporate event bookkeeping remain unverified.',
                             'No within-ticker source stitching or gap filling. FNSPID fallback is separately marked.',
                             'Raw FNSPID contains post-2021 rows; raw Yahoo metadata is current. Neither is delivered as model input.',
                             'Request failure does not establish that no free archive exists.'],
                'instruments': records}
    (OUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    (OUT / 'failures.json').write_text(json.dumps(failures, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({k: v for k, v in manifest.items() if k not in ['instruments', 'warnings', 'source_archive']}, ensure_ascii=True))


def defaultdict_counter(quotes):
    result = {}
    for row in quotes:
        month = row['date'][:7]
        if month not in result:result[month] = {'symbols': set(), 'rows': 0}
        result[month]['symbols'].add(row['ticker']);result[month]['rows'] += 1
    return result


if __name__ == '__main__':
    main()
