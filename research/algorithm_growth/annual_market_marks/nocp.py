"""Воспроизвести покрытие официальных цен Nasdaq на зафиксированном календаре."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
from gzip import open as gzip_open
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from urllib.parse import quote

import exchange_calendars as xcals


URL = 'https://api.nasdaq.com/api/company/'
ROOT = Path(__file__).resolve().parents[3]
S02 = ROOT / 'research/stages/s02/public_window_2026/audit.json.gz'
S02_SHA256 = '15428c03bd7dede2340cc8fb3bed4ad6257f4aab5960a351945fd5d275bfd463'
NOVEMBER_SHA256 = 'aee838a2d21e392565737a3d9a88b8c6e3b975f1174c24bc962256ee6cd109ae'
ITCH = ROOT / 'research/algorithm_growth/auction_itch_2026_witness/result.json'
ITCH_SHA256 = '11d20ec1e0d709d38df06ded8e272d7141c06712312faa904d082c44cb5336ea'
TRANSFERS = {'HLT': ('2026-11-05', 'https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-24'),
             'GM': ('2026-11-17', 'https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-27')}


def reference_universe(november_plan):
    prior = S02.read_bytes()
    if sha256(prior).hexdigest() != S02_SHA256:
        raise ValueError('Изменился исходный снимок десяти сигналов S02')
    plan = november_plan.read_bytes()
    if sha256(plan).hexdigest() != NOVEMBER_SHA256:
        raise ValueError('Изменился исходный ноябрьский список')
    current = json.loads(plan)
    if len(current) != 447 or len(set(current.values())) != 447:
        raise ValueError('Изменился ноябрьский список контроля S02')
    with gzip_open(S02, 'rt') as stream:
        signals = json.load(stream)['signals']
    candidates = {row['ticker'] for day in signals for row in day['records']
                  if row['analytical_eligible'] and row['status'] == 'admitted_dated_disclosed_cohort'}
    candidates.update(current.values())
    if len(candidates) != 473:
        raise ValueError('Изменилось объединение тикеров для рыночной сверки')
    return candidates


def expected_sessions(path):
    plan = json.loads(path.read_bytes())
    days = plan['sessions']
    if (not days or days[0] != '2025-12-31' or days[-1] > '2027-01-04'
            or plan['frozen_date_protocol_sha256'] != '6fa61e487bd683836ca9dc0d255a05ca579cf531c578eea83f9da378ec8dfa83'):
        raise ValueError('Изменились известные сессии замороженного окна')
    calendar = xcals.get_calendar('XNYS', start=days[0], end='2027-01-04')
    expected = [stamp.date().isoformat() for stamp in calendar.sessions_in_range(days[0], days[-1])]
    if days != expected:
        raise ValueError('Сессии расходятся с календарем XNYS')
    return days


def read_prices(path, receipt):
    body = path.read_bytes()
    if len(body) != receipt['file_bytes'] or sha256(body).hexdigest() != receipt['sha256']:
        raise ValueError(f'Отличаются байты ответа {path.name}')
    response = json.loads(body)
    code = response.get('status', {}).get('rCode')
    if not response.get('data'):
        return code, {}, Counter()
    data = response['data']
    if code != 200 or receipt['http_status'] != 200:
        raise ValueError(f'Неоднозначный статус ответа {path.name}')
    table = data['nocp']['nocpTable'] or []
    chart = data['nocp']['nocpChart'] or []
    prices, count = {}, Counter()
    for row, point in zip(table, chart, strict=True):
        day = datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
        price = Decimal(row['price'].removeprefix('$').replace(',', ''))
        chart_day = datetime.fromtimestamp(point['x'], timezone.utc).date().isoformat()
        if (not row['price'].startswith('$') or not price.is_finite() or price <= 0 or prices.get(day, price) != price
                or chart_day != day or Decimal(point['y']) != price):
            raise ValueError(f'Неоднозначная цена закрытия {path.name} {day}')
        prices[day] = price
        count[day] += 1
    return code, prices, count


def itch_controls(raw_dir, quotes, active):
    raw = ITCH.read_bytes()
    if sha256(raw).hexdigest() != ITCH_SHA256:
        raise ValueError('Изменился исходный контроль ITCH')
    snapshot = json.loads(raw)
    day = snapshot['source']['date']
    anchors = [row for row in snapshot['coverage']['rows']
               if row['listing_status'] == 'nasdaq_production' and row['q_status'] == 'positive']
    if len(anchors) != 130:
        raise ValueError('Изменился состав первичных закрытий ITCH')
    published = {row['ticker']: Decimal(row['returned_close_usd']) for row in quotes if row['session'] == day}
    counts = Counter()
    differing = []
    extra = []
    for row in anchors:
        ticker = row['ticker']
        trade, = row['crosses']
        actual = Decimal(trade['price_raw_1e4']).scaleb(-4)
        reported = published.get(ticker)
        if ticker not in active:
            folder = raw_dir / 'dated_controls'
            receipt = json.loads((folder / f'{ticker}.json').read_bytes())
            if receipt['ticker'] != ticker or receipt['url'] != f'{URL}{quote(ticker, safe="")}/historical-nocp?timeframe=y1':
                raise ValueError(f'Чужая квитанция исторического контроля {ticker}')
            provider_code, prices, duplicates = read_prices(folder / f'{ticker}.body', receipt)
            reported = prices.get(day)
            extra.append({'ticker': ticker, 'provider_code': provider_code, 'calendar_price': str(reported) if reported else None,
                          'returned_rows': sum(duplicates.values())})
        if reported is None:
            counts['not_observed_in_nocp'] += 1
        elif reported == actual:
            counts['exact_price_matches'] += 1
        else:
            counts['price_differences'] += 1
            differing.append({'ticker': ticker, 'itch_price': str(actual), 'nocp_price': str(reported)})
    return {'date': day, 'itch_positive_controls': len(anchors), **counts, 'differences': differing,
            'attempts_for_previous_listed_tickers_outside_current_directory': sorted(extra, key=lambda row: row['ticker'])}


def audit(raw, day_plan, november_plan):
    plan = json.loads((raw / 'plan.json').read_bytes())
    target = plan['symbols']
    file = (raw / 'nasdaqlisted.txt').read_bytes()
    if sha256(file).hexdigest() != plan['directory_sha256']:
        raise ValueError('Отличается снимок справочника Nasdaq')
    lines = file.decode('ascii').splitlines()
    active = {row['Symbol'] for row in csv.DictReader(lines[:-1], delimiter='|')
              if row['Market Category'] in {'Q', 'G', 'S'} and row['Test Issue'] == 'N' and row['ETF'] == 'N'}
    candidates = reference_universe(november_plan)
    if (len(target) != 150 or target != sorted(candidates & active) or lines[-1] != plan['directory_trailing_time']
            or sha256(november_plan.read_bytes()).hexdigest() != plan['november_plan_sha256']):
        raise ValueError('Изменился закрепленный список текущих листингов')
    days = expected_sessions(day_plan)
    coverage, quotes, contradictions, status = [], [], [], Counter()
    daily = dict.fromkeys(days, 0)
    for ticker in target:
        receipt_file = raw / f'{ticker}.json'
        if not receipt_file.exists():
            status['not_attempted'] += 1
            continue
        receipt = json.loads(receipt_file.read_bytes())
        if receipt['ticker'] != ticker or receipt['url'] != f'{URL}{quote(ticker, safe="")}/historical-nocp?timeframe=y1':
            raise ValueError(f'Другая квитанция Nasdaq {ticker}')
        if 'sha256' not in receipt:
            status['source_unavailable'] += 1
            continue
        code, prices, count = read_prices(raw / f'{ticker}.body', receipt)
        reported = prices.keys() & daily.keys()
        status['full' if len(reported) == len(days) else ('partial' if reported else 'empty')] += 1
        coverage.append({'ticker': ticker, 'provider_code': code, 'raw_rows': sum(count.values()),
                         'unique_dates': len(prices), 'calendar_prices': len(reported),
                         'matched_duplicates': sorted(day for day, repeats in count.items() if repeats > 1),
                         'first_returned_day': min(prices, default=''), 'last_returned_day': max(prices, default=''),
                         'missing_sessions': sorted(daily.keys() - prices.keys())})
        for day in sorted(reported):
            daily[day] += 1
            state = 'no_documented_listing_conflict'
            if ticker in TRANSFERS and day < TRANSFERS[ticker][0]:
                start, notice = TRANSFERS[ticker]
                state = 'before_documented_nasdaq_listing'
                contradictions.append({'ticker':ticker, 'session':day, 'returned_price_usd':str(prices[day]),
                                       'first_session_as_nasdaq_listing':start, 'listing_notice':notice})
            quotes.append({'ticker':ticker, 'session':day, 'returned_close_usd':str(prices[day]),
                           'listing_check':state})
    return {'calendar_sessions':len(days), 'opening_mark_session':days[0],
            'completed_transitions':len(days)-1, 'target_transitions':252,
            'target_tickers':len(target),'status_counts':dict(sorted(status.items())),
            'eligible_ticker_session_keys':len(target)*len(days),'observed_unique_prices':len(quotes),
            'daily_observations':daily,'by_ticker':coverage,'individual_executions_observed':0,
            'one_date_independent_itch_control': itch_controls(raw, quotes, active),
            'prices_before_documented_nasdaq_listing': contradictions,
            'pre_signal_availability_proven':False,'target_listing_basis':'2026-12-01_directory'}, quotes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--calendar-plan', type=Path, required=True)
    parser.add_argument('--november-plan', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, quotes = audit(args.raw, args.calendar_plan, args.november_plan)
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=['ticker','session','returned_close_usd','listing_check'], lineterminator='\n')
    writer.writeheader()
    writer.writerows(quotes)
    files = {'nasdaq_result.json': json.dumps(report, indent=2) + '\n', 'nasdaq_marks.csv': table.getvalue()}
    for name,value in files.items():
        path = args.out / name
        if args.check:
            if path.read_bytes() != value.encode(): raise ValueError(f'Отличается расчет {name}')
        else:
            path.write_bytes(value.encode())
    print({k:report[k] for k in ('calendar_sessions','target_tickers','status_counts','observed_unique_prices')})


if __name__ == '__main__':
    main()
