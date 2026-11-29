"""Compare official closing records in a public tick sample with Nasdaq CrossStats."""

from argparse import ArgumentParser
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

from research.completion.s01_nasdaq_cross_volume.audit import reports_from_raw

HERE = Path(__file__).resolve().parent
SESSION = '2022-01-03'
SYMBOLS = ('GOOG', 'MSFT')
EXCHANGE = {'1': 'Nasdaq', '8': 'NYSE Arca'}
SOURCE = {
    'url': 'https://tick.firstratedata.com/sample/tickhistory_sample.zip',
    'file': 'firstrate-tick-sample.zip',
    'bytes': 5928108,
    'sha256': '0afc1e8e2db7fc600b1321630de803c93982e3ee0ba219085a6ecbc2b1c395da',
}
CROSSSTATS = {
    'url': 'ftp://ftp.nasdaqtrader.com/Files/crosses/CrossStats20220103.txt',
    'date': SESSION,
    'file': 'CrossStats20220103.txt',
    'bytes': 361268,
    'sha256': '3d8b4a75899d9e18816693f78fe33c3f864a7e878f7ad8ed18bbee8b8b292040',
}


def official_rows(archive, symbol):
    path = f'{symbol}_Trade_{SESSION.replace("-", "_")}.txt'
    closes = []
    rows_read = 0
    with archive.open(path) as member, TextIOWrapper(member, encoding='ascii', newline='') as handle:
        for stamp, price, quantity, exchange, conditions in csv.reader(handle):
            rows_read += 1
            if 'C' not in conditions.split('-'):
                continue
            timestamp = datetime.fromisoformat(stamp)
            shares = int(quantity)
            if timestamp.date().isoformat() != SESSION or shares <= 0 or Decimal(price) <= 0:
                raise ValueError(f'Invalid official close record for {symbol}: {stamp}')
            closes.append({'timestamp_et': stamp, 'venue': EXCHANGE[exchange], 'price_usd': price,
                           'shares': shares, 'provider_condition': conditions})
    return rows_read, sorted(closes, key=lambda row: row['timestamp_et'])


def audit(raw):
    reserve = json.loads((HERE.parent / 's01_nasdaq_cross_volume' / 'sources.json').read_text())
    if SESSION in {receipt['date'] for receipt in reserve}:
        raise ValueError('Control session overlaps a reserved S01 boundary')
    archive_path = raw / SOURCE['file']
    if archive_path.stat().st_size != SOURCE['bytes'] or sha256(archive_path.read_bytes()).hexdigest() != SOURCE['sha256']:
        raise ValueError('Unexpected FirstRateData sample')
    reports, _ = reports_from_raw(raw, [CROSSSTATS])
    results = {}
    with ZipFile(archive_path) as archive:
        for symbol in SYMBOLS:
            count, closes = official_rows(archive, symbol)
            _, listing, cross_shares = reports[SESSION][symbol]
            if listing != 'Q' or {row['venue'] for row in closes} != set(EXCHANGE.values()) or len(closes) != 2:
                raise ValueError(f'Unexpected listing or official close count for {symbol}')
            nasdaq, = [row for row in closes if row['venue'] == 'Nasdaq']
            arca, = [row for row in closes if row['venue'] == 'NYSE Arca']
            results[symbol] = {
                'trade_rows_read': count,
                'listing_code': listing,
                'crossstats_nasdaq_closing_shares': cross_shares,
                'records': closes,
                'nasdaq_record_matches_crossstats_volume': nasdaq['shares'] == cross_shares,
                'first_official_record_is_nasdaq': closes[0]['venue'] == 'Nasdaq',
                'nasdaq_minus_arca_price_usd': str(Decimal(nasdaq['price_usd']) - Decimal(arca['price_usd'])),
            }
    return {'date': SESSION, 'outside_s01_boundary_calendar': True,
            'sources': [SOURCE, CROSSSTATS], 'symbols': results}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.raw)
    rendered = json.dumps(result, indent=2) + '\n'
    path = HERE / 'result.json'
    if args.check:
        if path.read_text() != rendered:
            raise SystemExit('FirstRateData close control result differs')
    else:
        path.write_text(rendered)
    print({symbol: item['nasdaq_record_matches_crossstats_volume'] for symbol, item in result['symbols'].items()})


if __name__ == '__main__':
    main()
