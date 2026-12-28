"""Audit dated, positive trading and halt evidence without admitting a simulated fill."""

import argparse
import csv
import hashlib
import io
import json
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s04/close_acceptance/status'
CAUSAL = ROOT / 'research/stage_close/s04_causal'
KEY = ['signal_date', 'security_id']
CUTOFF = date(2021, 12, 31)
NYSE = 'https://ftp.nyse.com/'
FINRA = 'https://cdn.finra.org/equity/regsho/daily/'
NASDAQ = 'https://www.nasdaqtrader.com/rss.aspx?'
NS = '{http://www.nasdaqtrader.com/}'


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def inputs():
    marks = pd.read_parquet(CAUSAL / 'nominal_signal_marks.parquet', columns=KEY + ['source_symbol'])
    opens = pd.read_parquet(CAUSAL / 'next_open_diagnostics.parquet', columns=KEY + ['next_scheduled_session'],
                            filters=[('next_scheduled_session', '<=', pd.Timestamp(CUTOFF))])
    result = opens.merge(marks, on=KEY, validate='one_to_one')
    result['day'] = pd.to_datetime(result.pop('next_scheduled_session')).dt.date
    assert not result.duplicated(['day', 'source_symbol']).any()
    assert (len(result), result['day'].nunique()) == (31336, 137)
    return result


def fetch(cache, name, url, offline, query_seconds=0):
    data_path = cache / f'{name}.body'
    receipt_path = cache / f'{name}.json'
    attempts = []
    if data_path.exists() and receipt_path.exists():
        raw = data_path.read_bytes()
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        assert receipt['url'] == url and receipt['sha256'] == sha256(raw)
        if offline or receipt['http_status'] == 200:
            return raw, receipt
        attempts.extend(receipt['attempts'])
    if offline:
        raise FileNotFoundError(receipt_path)
    for attempt in range(1 if query_seconds else 3):
        if query_seconds:
            stamp = cache / 'nasdaq_rss_last_request.txt'
            if stamp.exists():
                delay = float(stamp.read_text()) + query_seconds - time.time()
                time.sleep(max(0, delay))
            stamp.write_text(str(time.time()))
        try:
            with requests.get(url, timeout=17) as response:
                raw = response.content
                status = response.status_code
                attempts.append(status)
                final_url = response.url
                mime = response.headers.get('Content-Type')
            if status < 500:
                break
        except requests.RequestException as exc:
            attempts.append(type(exc).__name__)
            raw, status, final_url, mime = b'', None, None, None
        if attempt < 2 and not query_seconds:
            time.sleep(attempt + 1)
    receipt = {'name': name, 'url': url, 'final_url': final_url, 'http_status': status,
               'content_type': mime, 'bytes': len(raw), 'sha256': sha256(raw), 'attempts': attempts,
               'checked_utc': datetime.now(timezone.utc).isoformat(timespec='seconds')}
    data_path.write_bytes(raw)
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    return raw, receipt


def volume_rows(raw, day, symbols):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), delimiter='|')
    assert reader.fieldnames is not None and {'Date', 'Symbol', 'Market'}.issubset(reader.fieldnames)
    total_field = next(field for field in reader.fieldnames if field.replace(' ', '') == 'TotalVolume')
    rows = {}
    for row in reader:
        if len(row['Date']) < 8:
            continue
        assert row['Date'] == day.strftime('%Y%m%d')
        symbol = row['Symbol'].strip()
        if symbol in symbols:
            assert symbol not in rows
            rows[symbol] = (int(row[total_field]), row['Market'])
    return rows


def status_rows(raw, day, extension):
    if extension == 'xls':
        import xlrd

        sheet = xlrd.open_workbook(file_contents=raw).sheet_by_index(0)
        if not sheet.nrows:
            return []
        rows = (sheet.row_values(n) for n in range(sheet.nrows))
    else:
        rows = csv.reader(io.StringIO(raw.decode('cp1252')), delimiter='|')
    result = []
    for row in rows:
        if not row or not isinstance(row[0], str) or '/' not in row[0]:
            continue
        if len(row) < 8:
            raise ValueError(f'Unexpected LULD row with {len(row)} columns')
        trigger = datetime.strptime(row[0].strip(), '%m/%d/%Y').date()
        assert trigger == day
        result.append(dict(zip(('trigger_date', 'primary_exchange', 'source_symbol', 'name', 'halt_time_et',
                                'resume_time_et', 'lower_band', 'upper_band'),
                               [trigger.isoformat()] + [str(item).strip() for item in row[1:8]])))
    return result


def daily_job(cache, day, symbols, offline):
    d = day.strftime('%Y%m%d')
    y, m = d[:4], d[:6]
    name = 'NYSEshvol'
    urls = {'nyse': f'{NYSE}ShortData/{name}/{name}{y}/{name}{m}/{name}{d}.txt'}
    if day >= date(2018, 8, 1):
        urls['finra_cnms'] = f'{FINRA}CNMSshvol{d}.txt'
    else:
        urls.update({label: f'{FINRA}{prefix}shvol{d}.txt'
                     for label, prefix in [('finra_nasdaq_trf', 'FNSQ'), ('finra_nyse_trf', 'FNYX')]})
    volumes, receipts, events = {}, [], []
    for source, url in urls.items():
        raw, receipt = fetch(cache, f'{source}_{d}', url, offline)
        if receipt['http_status'] == 200:
            volumes[source] = volume_rows(raw, day, symbols)
        receipts.append(receipt)
    if day >= date(2015, 1, 1):
        name = 'NYSEGroupLULDCircuitBreakers'
        base = f'{NYSE}{name}/{name}{y}/{name}{m}/{name}{d}'
        extensions = ('txt', 'xls') if day < date(2015, 6, 1) else ('xls',)
        for extension in extensions:
            raw, receipt = fetch(cache, f'luld_{d}_{extension}', f'{base}.{extension}', offline)
            receipts.append(receipt)
            if receipt['http_status'] == 200:
                events = status_rows(raw, day, extension)
                break
    return day, volumes, receipts, events


def rss_job(cache, mode, day, offline):
    assert mode in {'haltdate', 'resumedate'} and day <= CUTOFF
    fmt = day.strftime('%m%d%Y')
    url = NASDAQ + urlencode({'feed': 'tradehalts', mode: fmt})
    raw, receipt = fetch(cache, f'nasdaq_rss_{mode}_{fmt}', url, offline, query_seconds=60)
    if receipt['http_status'] != 200:
        return receipt, []
    channel = ElementTree.fromstring(raw).find('channel')
    items = channel.findall('item')
    assert int(channel.findtext(NS + 'numItems')) == len(items)
    records = []
    for item in items:
        row = {child.tag.removeprefix(NS): (child.text or '').strip() for child in item if child.tag.startswith(NS)}
        key = 'HaltDate' if mode == 'haltdate' else 'ResumptionDate'
        assert datetime.strptime(row[key], '%m/%d/%Y').date() == day
        if row['ResumptionDate'] and datetime.strptime(row['ResumptionDate'], '%m/%d/%Y').date() > CUTOFF:
            for field in ['ResumptionDate', 'ResumptionQuoteTime', 'ResumptionTradeTime']:
                row[field] = ''
        row['request'] = f'{mode}:{day}'
        records.append(row)
    return receipt | {'record_count': len(records)}, records


def write_csv(name, rows):
    compression = {'method': 'gzip', 'mtime': 0} if name.endswith('.gz') else None
    pd.DataFrame(rows).to_csv(OUT / name, index=False, lineterminator='\n', compression=compression)


def run(cache, offline, workers):
    universe = inputs()
    groups = list(universe.groupby('day'))
    result_rows, event_rows, coverage, receipts = [], [], [], []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        jobs = [executor.submit(daily_job, cache, day, set(frame.source_symbol), offline) for day, frame in groups]
        for (_, frame), job in zip(groups, jobs):
            day, volumes, day_receipts, events = job.result()
            receipts.extend(day_receipts)
            by_symbol = {row.source_symbol: row.security_id for row in frame.itertuples()}
            matches = [event | {'security_id': by_symbol[event['source_symbol']]} for event in events
                       if event['source_symbol'] in by_symbol]
            event_rows.extend(matches)
            counts = Counter()
            for row in frame.itertuples(index=False):
                base = {'signal_date': row.signal_date, 'day': day, 'security_id': row.security_id,
                        'source_symbol': row.source_symbol}
                exchanges = {}
                for source, entries in volumes.items():
                    item = entries.get(row.source_symbol)
                    if item:
                        exchanges.update({source + '_total_volume': item[0], source + '_market': item[1]})
                positive_nyse = (exchanges.get('nyse_total_volume') or 0) > 0
                positive_finra = any(value > 0 for field, value in exchanges.items()
                                     if field.startswith('finra_') and field.endswith('_total_volume'))
                counts.update({'nyse_positive': positive_nyse, 'finra_positive': positive_finra,
                               'any_positive': positive_nyse or positive_finra})
                result_rows.append(base | exchanges)
            coverage.append({'day': day, 's04_keys': len(frame), 'nyse_file_available': 'nyse' in volumes,
                             'finra_files_available': ','.join(sorted(set(volumes) - {'nyse'})),
                             'luld_http': next((r['http_status'] for r in reversed(day_receipts)
                                               if r['name'].startswith('luld_')), None),
                             'luld_requested': any(r['name'].startswith('luld_') for r in day_receipts),
                             'luld_all_events': len(events), 'luld_s04_events': len(matches), **counts})
    write_csv('daily_volume_matches.csv.gz', result_rows)
    write_csv('nyse_luld_matches.csv', event_rows)
    write_csv('coverage_by_session.csv', coverage)
    report = {'input_files': {name: sha256((CAUSAL / name).read_bytes()) for name in
                             ('nominal_signal_marks.parquet', 'next_open_diagnostics.parquet')},
              'code_sha256': sha256(Path(__file__).read_bytes()), 'development_cutoff': str(CUTOFF),
              's04_keys': len(universe), 's04_sessions': len(groups),
              'totals': {k: sum(row[k] for row in coverage) for k in
                         ['nyse_positive', 'finra_positive', 'any_positive', 'luld_all_events', 'luld_s04_events']},
              'source_receipts': receipts}
    (OUT / 'volume_luld_run.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(report['totals'], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path(tempfile.gettempdir()) / 'vkr-s04-status')
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--workers', type=int, default=5)
    parser.add_argument('--rss', nargs='*', metavar='MODE:YYYY-MM-DD')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    if args.rss is None:
        run(args.cache, args.offline, args.workers)
    else:
        results = [rss_job(args.cache, mode, date.fromisoformat(day), args.offline)
                   for mode, day in (entry.split(':', 1) for entry in args.rss)]
        write_csv('nasdaq_rss_observations.csv.gz', [row for _, rows in results for row in rows])
        (OUT / 'nasdaq_rss_run.json').write_text(json.dumps([r for r, _ in results], indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
