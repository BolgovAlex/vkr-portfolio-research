"""Freeze the S04 Treasury ETF quote evidence without retaining reserved outcomes."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

from tools.data_foundation.sources_cta_summary import INDEX


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / '.research_work/funds_r4'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
SYMBOLS = ('SHY', 'IEF')
YEARS = {2014: '2013-12-31', 2020: '2019-12-31'}
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
NASDAQ = 'https://api.nasdaq.com/api/'
HEADERS = {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*',
           'Origin': 'https://www.nasdaq.com', 'Referer': 'https://www.nasdaq.com/'}


def expected_sessions(year):
    with CALENDAR.open(encoding='utf-8', newline='') as source:
        return [row['date'] for row in csv.DictReader(source)
                if YEARS[year] <= row['date'] <= f'{year}-12-31']


def yahoo_url(symbol, year):
    def timestamp(day):
        return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
    start, end = timestamp(YEARS[year]), timestamp(f'{year + 1}-01-01')
    return (f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}'
            f'?period1={start}&period2={end}&interval=1d&events=div%2Csplits')


def nasdaq_url(symbol, offset):
    return (f'{NASDAQ}quote/{symbol}/historical?assetclass=etf'
            f'&fromdate=2019-12-31&limit=254&offset={offset}')


def receipt(response, count, digest):
    return {'url': response.url, 'http_status': response.status, 'bytes': count,
            'sha256': digest, 'last_modified': response.headers.get('Last-Modified'),
            'http_date': response.headers.get('Date'), 'etag': response.headers.get('ETag')}


def verify_bytes(response, count):
    length = response.headers.get('Content-Length')
    if length and int(length) != count:
        raise ValueError(f'HTTP Content-Length {length} differs from {count}')


def cta_record(day, data):
    digest = sha256()
    banner, header = data.readline(), data.readline()
    day_value = date.fromisoformat(day)
    normalized = ' '.join(banner.decode('ascii').split()).replace(' 0', ' ')
    if f'{day_value:%b} {day_value.day} ' not in normalized or str(day_value.year) not in normalized:
        raise ValueError(f'CTA banner date disagrees with {day}')
    names = next(csv.reader([header.decode('ascii')]))
    legacy = names[5:8] == ['Symbol', 'Suffix', 'PartId']
    modern = names[:5] == ['Msg Cat/Type', 'TransTime', 'SeqNum', 'Symbol', 'instrumentType']
    if not (legacy or modern):
        raise ValueError(f'Unexpected CTA schema on {day}')
    for line in (banner, header):
        digest.update(line)
    count = len(banner) + len(header)
    selected = []
    for line_number, line in enumerate(data, 3):
        count += len(line)
        digest.update(line)
        fields = line.split(b',', 8)
        if len(fields) < 8:
            continue
        if legacy:
            eod_equity = fields[0] == b'Equity' and fields[1] in (b'Con_EOD', b'Part_EOD')
            symbol = fields[5]
        else:
            eod_equity = fields[4] == b'Equity' and fields[0] in (
                b'ConsolidatedEODSummary', b'ParticipantEODSummary', b'ConsEOD', b'PartEOD')
            symbol = fields[3]
        if eod_equity and symbol.strip() in (b'IEF', b'SHY'):
            selected.append([line_number, line.decode('ascii')])
    return banner.decode('ascii'), header.decode('ascii'), selected, count, digest.hexdigest()


def freeze_cta(day):
    path = WORK / f'cta_{day}.json'
    if path.exists():
        return
    stem = day.replace('-', '')
    url = INDEX + f'CTA.Summary.EODSUM.{stem}.csv'
    for attempt in range(3):
        try:
            request = Request(url, headers={'User-Agent': 'VKR academic price validation/1.0'})
            with urlopen(request, timeout=35) as response:
                banner, header, selected, count, digest = cta_record(day, response)
                verify_bytes(response, count)
                result = {'receipt': receipt(response, count, digest),
                          'banner': banner, 'header': header, 'selected': selected}
            path.write_text(json.dumps(result) + '\n', encoding='utf-8')
            return
        except (OSError, ValueError) as error:
            if attempt == 2:
                return f'{day} {error!r}'
            time.sleep(1 + 2 * attempt)
    raise AssertionError(day)


def freeze_bounded_quote_file(path, url, sessions, provider):
    if not path.exists():
        with urlopen(Request(url, headers=HEADERS), timeout=40) as response:
            payload = response.read()
            verify_bytes(response, len(payload))
            source_receipt = receipt(response, len(payload), sha256(payload).hexdigest())
    else:
        payload = path.read_bytes()
        source_receipt = {'url': url, 'bytes': len(payload), 'sha256': sha256(payload).hexdigest()}
    data = json.loads(payload)
    if provider == 'nasdaq':
        actual = [datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
                  for row in (data['data']['tradesTable']['rows'] or [])]
    else:
        actual = [datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
                  for stamp in data['chart']['result'][0]['timestamp']]
    if sorted(actual) != sessions:
        raise ValueError(f'Date coverage changed in {url} ({len(actual)} rows)')
    path.write_bytes(payload)
    return source_receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cta', choices=('sample', 'full'), default='sample')
    parser.add_argument('--date', action='append', help='Recheck just this CTA archive date')
    parser.add_argument('--nasdaq-offset', type=int, default=1477)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    quotes = {}
    for year in YEARS:
        sessions = expected_sessions(year)
        for symbol in SYMBOLS:
            quotes[f'yahoo_{symbol}_{year}'] = freeze_bounded_quote_file(
                WORK / f'yahoo_{symbol}_{year}', yahoo_url(symbol, year), sessions, 'yahoo')
            if year == 2020:
                quotes[f'nasdaq_historical_{symbol}_{year}'] = freeze_bounded_quote_file(
                    WORK / f'nasdaq_historical_{symbol}_{year}', nasdaq_url(symbol, args.nasdaq_offset), sessions, 'nasdaq')
    (WORK / 'quote_receipts.json').write_text(json.dumps(quotes, indent=2) + '\n', encoding='utf-8')

    sessions_2014 = expected_sessions(2014)[1:]
    if args.date:
        dates = args.date
    elif args.cta == 'sample':
        dates = sorted(set([sessions_2014[0], sessions_2014[-1], '2020-03-18'] + [
            day for first, day in zip(expected_sessions(2014), sessions_2014, strict=False)
            if first[:7] != day[:7]
        ]))
    else:
        # First session after a month-end signal and last mark of the year first.
        priority = {day for prev, day in zip(expected_sessions(2014), sessions_2014, strict=False)
                    if prev[:7] != day[:7]} | {sessions_2014[-1]}
        dates = sorted(priority) + [day for day in sessions_2014 if day not in priority]
    if set(dates) - (set(sessions_2014) | {'2020-03-18'}):
        raise ValueError('CTA evidence download accepts 2014 project sessions and the fixed 2020 control date.')
    with ThreadPoolExecutor(args.workers) as pool:
        pending = {pool.submit(freeze_cta, day): day for day in dates}
        for future in as_completed(pending):
            issue = future.result()
            if issue:
                print(issue, flush=True)


if __name__ == '__main__':
    main()
