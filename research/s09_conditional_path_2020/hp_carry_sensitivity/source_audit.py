"""Проверка номинальных цен остатка HP по датированным сводкам CTA."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation.sources_cta_summary import parse_summary


BASE = 'https://ftp.nyse.com/cts_summary_files/'
FIRST = '2020-11-02'
LAST = '2020-12-30'
SYMBOL = 'HP'
DIVIDEND = {
    'ex_date': '2020-11-12',
    'record_date': '2020-11-13',
    'payable_date': '2020-12-01',
    'usd_per_share': '0.25',
    'declared_date': '2020-09-09',
    'source': 'https://www.sec.gov/Archives/edgar/data/46765/000004676520000030/q4fy20earningsrelease.htm',
    'ex_date_source': 'Yahoo cash event in the frozen JohnBrick archive, also reported by ChartExchange',
}


def participant(content):
    stream = io.TextIOWrapper(io.BytesIO(content), encoding='ascii', newline='')
    stream.readline()
    rows = (row for row in csv.DictReader(stream)
            if row['Symbol'] == SYMBOL and row['instrumentType'] == 'Equity')
    candidates = [row for row in rows if row['Msg Cat/Type'] == 'ParticipantEODSummary' and row['partiId'] == 'NYSE']
    return max(candidates, key=lambda row: (row['TransTime'], int(row['SeqNum'].lstrip('_'))))


def cents(value):
    return format(Decimal(str(value)).quantize(Decimal('0.01')), '.2f')


def collect(directory, calendar, alternate):
    with calendar.open() as stream:
        dates = [row['date'] for row in csv.DictReader(stream) if FIRST <= row['date'] <= LAST]
    if len(dates) != 41 or sorted(set(dates)) != dates or (dates[0], dates[-1]) != (FIRST, LAST):
        raise ValueError('Календарь HP изменился')
    secondary = pd.read_parquet(alternate, filters=[('ticker', '=', SYMBOL)],
                                columns=['date', 'close', 'volume', 'dividends', 'stock_splits'])
    secondary['date'] = pd.to_datetime(secondary['date']).dt.strftime('%Y-%m-%d')
    secondary = secondary.set_index('date', verify_integrity=True).loc[FIRST:LAST]
    if list(secondary.index) != dates or (secondary['volume'] <= 0).any():
        raise ValueError('Сравнительный ценовой ряд неполон')
    actions = secondary.loc[secondary['dividends'].ne(0), 'dividends']
    if actions.index.tolist() != [DIVIDEND['ex_date']] or cents(actions.iloc[0]) != DIVIDEND['usd_per_share']:
        raise ValueError('Изменились сравнительные условия дивиденда HP')
    if secondary['stock_splits'].ne(0).any():
        raise ValueError('В контрольных строках обнаружен сплит')

    rows = []
    for day in dates:
        name = f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
        content = (directory / name).read_bytes()
        if not content.endswith(b'\n'):
            raise ValueError(f'Отсутствует последняя строка: {day}')
        market_rows, _, _, schema = parse_summary(content, {SYMBOL}, date.fromisoformat(day))
        record, = market_rows
        independent = participant(content)
        close = cents(independent['lastClosePrice'])
        volume = int(independent['totalVolume'])
        if (record['cta_primary_listing_market'] != 'NYSE' or independent['prevClosePriceDate'].strip().strip('_')
                or Decimal(close) <= 0 or volume <= 0
                or record['cta_primary_close_usd'] is None or cents(record['cta_primary_close_usd']) != close
                or int(record['cta_primary_volume']) != volume or record['cta_primary_time'] != independent['TransTime']):
            raise ValueError(f'Два разбора не подтвердили свежую отметку: {day}')
        second = cents(secondary.loc[day, 'close'])
        rows.append({'date': day, 'url': BASE + name, 'sha256': hashlib.sha256(content).hexdigest(),
                     'bytes': len(content), 'format': schema, 'independent_source': 'NYSE participant EODSUM',
                     'primary_time': record['cta_primary_time'], 'primary_line': record['cta_primary_source_line'],
                     'primary_volume': volume, 'nominal_close_usd': close, 'alternate_close_usd': second})
    if rows[0]['nominal_close_usd'] != '15.66':
        raise ValueError('Отметка предыдущего дня расходится с исходной книгой')
    return {'security_id': 'CUSIP.423452101', 'symbol': SYMBOL, 'currency': 'USD', 'primary_mic': 'XNYS',
            'scope': 'daily valuation of carried HP only, no execution evidence',
            'baseline_check': rows[0], 'evidence': rows[1:],
            'nominal_closes_usd': {row['date']: row['nominal_close_usd'] for row in rows[1:]},
            'alternate_price_matches': sum(row['nominal_close_usd'] == row['alternate_close_usd'] for row in rows[1:]),
            'dividend': DIVIDEND}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for arg in ('raw', 'calendar', 'alternate', 'output'):
        parser.add_argument(f'--{arg}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = collect(args.raw, args.calendar, args.alternate)
    encoded = (json.dumps(result, ensure_ascii=False, indent=2) + '\n').encode()
    if args.check:
        if args.output.read_bytes() != encoded:
            raise ValueError('Изменились цены или квитанции HP')
    else:
        args.output.write_bytes(encoded)
    print(len(result['nominal_closes_usd']), result['alternate_price_matches'], hashlib.sha256(encoded).hexdigest())
