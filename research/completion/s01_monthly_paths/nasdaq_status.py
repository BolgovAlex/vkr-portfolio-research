"""Архив общерыночных сообщений Nasdaq на границах календаря S01."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen


HERE = Path(__file__).resolve().parent
API = 'https://www.nasdaqtrader.com/RPCHandler.axd'
FORM = 'https://www.nasdaqtrader.com/Trader.aspx?id=MarketSystemStatusSearch'
METHOD = 'BL_SystemStatusMarkets.GetSysStatusSearchPageData'
EMPTY = 'There are no messages available'


def query(start, end, subject, market):
    start, end = [date.fromisoformat(value).strftime('%m/%d/%Y') for value in (start, end)]
    body = {
        'id': 1,
        'method': METHOD,
        'params': ['SystemStatusSearchResults.html', subject, start, end, market, ''],
        'version': '1.1',
    }
    headers = {'User-Agent': 'Mozilla/5.0', 'Referer': FORM, 'Content-Type': 'application/json'}
    request = Request(API, data=json.dumps(body, separators=(',', ':')).encode(), headers=headers, method='POST')
    with urlopen(request, timeout=40) as response:
        assert response.status == 200
        return response.read()


def parse(body, start, end):
    page = json.loads(body)['result']
    expected = [date.fromisoformat(day).strftime('%b %d, %Y') for day in (start, end)]
    assert ' - '.join(expected) in page, (start, end)
    records = []
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', page, re.I | re.S):
        parts = re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.I | re.S)
        if len(parts) != 4:
            continue
        cells = [' '.join(unescape(re.sub(r'<[^>]+>', ' ', part)).split()) for part in parts]
        market, day, time, headline = cells
        normalized = datetime.strptime(day, '%b %d, %Y').date().isoformat()
        assert start <= normalized <= end
        datetime.strptime(time, '%H:%M:%S ET')
        records.append({'market': market, 'date': normalized, 'time_et': time.removesuffix(' ET'), 'headline': headline})
    assert records or EMPTY in page, (start, end)
    return records


def fingerprint_notices(rows):
    return [{'market': row['market'], 'date': row['date'], 'time_et': row['time_et'],
             'text_sha256': sha256(row['headline'].encode()).hexdigest()} for row in rows]


def audit(calendar_path, raw, download):
    data = calendar_path.read_bytes()
    plan = json.loads((HERE / 'protocol.json').read_text())
    assert sha256(data).hexdigest() == plan['calendar_evidence_sha256']
    calendar = json.loads(data)
    rows_path = calendar_path.with_name('calendar.csv')
    assert sha256(rows_path.read_bytes()).hexdigest() == plan['calendar_rows_sha256']
    with rows_path.open(newline='') as stream:
        boundaries = list(csv.DictReader(stream))
    days = [row['opening'] for row in boundaries] + [boundaries[-1]['ending_mark']]
    assert days == sorted(set(days)) and len(days) == calendar['calendar_boundaries']
    assert all(row['ending_mark'] == day for row, day in zip(boundaries, days[1:], strict=True))
    ranges = [(f'{year}-01-01', f'{year}-12-31') for year in range(2022, 2026)]
    ranges.append(('2026-01-01', days[-1]))
    jobs = {f'{first[:4]}_{subject}': (first, last, subject, 'NASDAQ')
            for first, last in ranges for subject in ('All', 'SSTAT')}
    jobs.update({
        'october_entry': ('2023-10-02', '2023-10-02', 'All', 'NASDAQ'),
        'october_exit': ('2023-11-01', '2023-11-01', 'All', 'NASDAQ'),
        'exit_all_markets': ('2023-11-01', '2023-11-01', 'All', 'All'),
        'outage_control': ('2024-03-18', '2024-03-18', 'All', 'NASDAQ'),
    })

    def acquire(job):
        name, (first, last, subject, market) = job
        path = raw / f'{name}.json'
        body = query(first, last, subject, market) if download else path.read_bytes()
        rows = parse(body, first, last)
        if download:
            path.write_bytes(body)
        receipt = {'from': first, 'to': last, 'subject': subject, 'market': market,
                   'records': len(rows), 'bytes': len(body), 'sha256': sha256(body).hexdigest()}
        return name, rows, receipt

    raw.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(acquire, jobs.items()))
    responses = {name: rows for name, rows, _ in values}
    notices = [row for name, rows, _ in values if name.endswith('_All') for row in rows if row['date'] in days]
    sstat = [row for name, rows, _ in values if name.endswith('_SSTAT') for row in rows if row['date'] in days]
    counts, system = [Counter(row['date'] for row in group) for group in (notices, sstat)]
    for label in ('october_entry', 'october_exit'):
        assert len(responses[label]) == counts[jobs[label][0]]
    assert responses['outage_control']
    assert all(row['market'] == 'NASDAQ' for row in [*notices, *sstat, *responses['outage_control']])
    assert all(row['market'] != 'NASDAQ' for row in responses['exit_all_markets'])
    return {
        'form': FORM, 'api': API, 'method': METHOD, 'boundaries_checked': len(days),
        'all_notices_on_boundaries': len(notices), 'boundaries_with_all_notices': len(counts),
        'system_filter_notices_on_boundaries': len(sstat), 'boundaries_with_system_filter_notices': len(system),
        'days': {day: {'all_nasdaq': counts[day], 'system_filter_nasdaq': system[day]} for day in days},
        'system_filter_notices': fingerprint_notices(sstat),
        'june_2024_nasdaq_all_notices': fingerprint_notices([r for r in notices if r['date'] == '2024-06-03']),
        'october_exit_all_markets_notices': fingerprint_notices(responses['exit_all_markets']),
        'outage_control': fingerprint_notices(responses['outage_control']),
        'scope': 'Market operator notices only. Individual closing trades, instrument status and order fills are not observed in this archive.',
        'receipts': {name: receipt for name, _, receipt in values},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--calendar', type=Path, required=True)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    body = json.dumps(audit(args.calendar, args.raw, args.download), ensure_ascii=False, indent=2) + '\n'
    path = HERE / 'nasdaq_status.json'
    if args.check:
        if path.read_text() != body:
            raise SystemExit(f'Архив отличается: {path}')
    else:
        path.write_text(body)


if __name__ == '__main__':
    main()
