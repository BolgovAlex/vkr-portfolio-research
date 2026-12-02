"""Recheck all five selected 253-session OHLCV windows from original archives."""

import argparse
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import file_digest, sha256
from io import StringIO
import json
from pathlib import Path
from zipfile import ZipFile

import exchange_calendars as xcals
import pandas as pd

from audit import HERE, ROOT, calculate, frozen


FIELDS = ('open', 'high', 'low', 'close', 'volume')


def archive_slice(archive, member, identifier, wanted, fields, first, last):
    result = {}
    with ZipFile(archive) as source, source.open(member) as body:
        for rows in pd.read_csv(body, usecols=[identifier, 'date', *fields], dtype=str, chunksize=500_000):
            filtered = rows[rows[identifier].isin(wanted) & rows.date.between(first, last)]
            current = {(row[identifier], row['date']): tuple(Decimal(row[field]) for field in fields)
                       for row in filtered.to_dict('records')}
            if len(current) != len(filtered) or current.keys() & result.keys():
                raise ValueError(f'Duplicate keys in {member}')
            result.update(current)
    return result


def verify_archive(path, fingerprint):
    with path.open('rb') as body:
        if file_digest(body, 'sha256').hexdigest() != fingerprint:
            raise ValueError(f'Raw archive hash differs: {path.name}')


def read_member(path, member, fingerprint):
    with ZipFile(path) as archive:
        payload = archive.read(member)
    if sha256(payload).hexdigest() != fingerprint:
        raise ValueError(f'Raw source member hash differs: {member}')
    return payload


def validate(args):
    protocol = json.loads((HERE / 'protocol.json').read_bytes())
    report = calculate(args.root)
    if report != json.loads((HERE / 'result.json').read_bytes()):
        raise ValueError('Frozen sensitivity result must match before the raw replay')
    windows = report['selected_windows']
    first, last = min(window['first_session'] for window in windows), max(protocol['signals'])
    near, eodhd = (json.loads(frozen(args.root / relative, digest))
                   for relative, digest in (protocol['inputs'][key] for key in ('candles', 'eodhd')))
    verify_archive(args.crsp, near['receipts']['crsp']['sha256'])
    verify_archive(args.wiki, near['receipts']['wiki']['sha256'])
    anchors = archive_slice(args.crsp, 'crsp_data_dump_daily.csv', 'PERMNO',
                            {str(row['permno']) for row in windows}, ('PRC',), first, last)
    bars = archive_slice(args.wiki, 'WIKI_PRICES.csv', 'ticker',
                         {row['symbol'] for row in windows if row['source'] == 'WIKI'}, FIELDS, first, last)
    mas_bytes = read_member(args.kibot, 'MAS.csv', near['receipts']['kibot']['MAS']['sha256'])
    aapl_bytes = read_member(args.eodhd, 'AAPL-early.json', eodhd['source']['sha256'])
    mas_rows = list(csv.reader(StringIO(mas_bytes.decode())))
    aapl_rows = json.loads(aapl_bytes, parse_float=Decimal)
    mas = {('MAS', datetime.strptime(row[0], '%m/%d/%Y').date().isoformat()):
           tuple(Decimal(value) for value in row[1:]) for row in mas_rows}
    aapl = {('AAPL', row['date']): tuple(Decimal(row[key]) for key in FIELDS) for row in aapl_rows}
    if len(mas) != len(mas_rows) or len(aapl) != len(aapl_rows):
        raise ValueError('Duplicate provider dates')
    bars.update(mas)
    bars.update(aapl)

    standard = Decimal(protocol['tolerance_percent'][0])
    sessions = xcals.get_calendar('XNYS', start='1990-01-01', end='1993-01-01').sessions
    for row in windows:
        eligible = sessions[sessions <= row['signal']][-protocol['window_sessions']:]
        dates = [session.date().isoformat() for session in eligible]
        if (len(set(dates)), dates[0], dates[-1]) != (row['valid_bars'], row['first_session'], row['signal']):
            raise ValueError(f'Calendar mismatch: {row}')
        failed = []
        for day in dates:
            opening, high, low, close, volume = bars[row['symbol'], day]
            anchor, = anchors[str(row['permno']), day]
            if not (0 < low <= min(opening, close) <= max(opening, close) <= high and volume > 0 and anchor > 0):
                raise ValueError(f'Incoherent OHLCV/anchor: {row["symbol"]} {day}')
            if abs(close - anchor) * 100 > anchor * standard:
                failed.append((day, close, anchor))
        if failed != [(row['exception_session'], Decimal(row['source_close']), Decimal(row['crsp_close']))]:
            raise ValueError(f'Strict tolerance exceptions differ: {row}')
        print(row['signal'], row['symbol'], row['permno'], f'{len(dates)} OHLCV, 1 exact price exception')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    for archive in ('crsp', 'wiki', 'kibot', 'eodhd'):
        parser.add_argument(f'--{archive}', required=True, type=Path)
    validate(parser.parse_args())
