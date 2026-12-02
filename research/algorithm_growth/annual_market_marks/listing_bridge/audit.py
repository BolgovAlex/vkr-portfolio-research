"""Reproduce the dated price bridge from hash-locked CTA and Nasdaq inputs."""

import argparse
from collections import Counter
import csv
from decimal import Decimal
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
MARKS = HERE.parent


def input_bytes(archive, protocol):
    with ZipFile(archive) as source:
        inputs = {key: source.read(member) for key, member in protocol['archive_members'].items()}
    for key, name in (
        ('cta_receipt', 'cta_result.json'),
        ('nocp_receipt', 'nasdaq_result.json'),
        ('dec01', 'dec01_prices.csv'),
        ('dash', 'dash_alternate/bars.csv'),
    ):
        inputs[key] = (MARKS / name).read_bytes()
    if {key: sha256(value).hexdigest() for key, value in inputs.items()} != protocol['input_sha256']:
        raise ValueError('Input differs from the frozen source digest')
    return inputs


def price_index(payload, ticker_field, date_field, price_field, ticker=None):
    values = {}
    for row in csv.DictReader(StringIO(payload.decode())):
        key = (ticker if ticker is not None else row[ticker_field], row[date_field])
        price = Decimal(row[price_field])
        if key in values or not price.is_finite() or price <= 0:
            raise ValueError(f'Invalid or repeated price key: {key}')
        values[key] = price
    return values


def calculate(archive):
    protocol_bytes = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(protocol_bytes)
    data = input_bytes(archive, protocol)
    nasdaq_report = json.loads(data['nocp_receipt'])
    cta_report = json.loads(data['cta_receipt'])
    days = sorted(day['date'] for day in cta_report['daily_source_observations'] if day['status'] == 'verified')
    symbols = sorted({row['ticker'] for row in nasdaq_report['by_ticker']})
    if (len(days), days[-1], len(symbols)) != (231, protocol['window_end'], 150):
        raise ValueError('CTA sessions or Nasdaq reference universe changed')
    if days[:-1] != sorted(nasdaq_report['daily_observations']):
        raise ValueError('The Nasdaq baseline differs from the CTA session prefix')

    baseline = price_index(data['nocp'], 'ticker', 'session', 'returned_close_usd')
    extension = price_index(data['dec01'], 'ticker', 'date', 'returned_nocp_usd')
    if len(baseline) != nasdaq_report['observed_unique_prices'] or baseline.keys() & extension.keys():
        raise ValueError('The two NOCP snapshots overlap or the baseline count changed')
    nocp = baseline | extension
    dash = price_index(data['dash'], '', 'date', 'close', 'DASH')
    cta_bytes = gzip.decompress(data['cta'])
    if sha256(cta_bytes).hexdigest() != cta_report['uncompressed_csv_sha256']:
        raise ValueError('CTA price table does not match the published receipt')
    transfers = protocol['transfers']
    cta = {}
    for row in csv.DictReader(StringIO(cta_bytes.decode())):
        symbol = row['symbol']
        price = row['primary_close_usd']
        if symbol in transfers and row['cta_primary_market'] == 'NYSE' and price:
            key = (symbol, row['date'])
            price, volume = Decimal(price), Decimal(row['primary_shares'])
            if key in cta or not price.is_finite() or not volume.is_finite() or price <= 0 or volume <= 0:
                raise ValueError(f'Invalid or repeated primary CTA key: {key}')
            cta[key] = (price, int(row['primary_source_line']))

    expected = {(ticker, day) for ticker in symbols for day in days}
    if nocp.keys() - expected or dash.keys() != {('DASH', day) for day in days}:
        raise ValueError('Price tables differ from the frozen ticker or session set')
    counts = Counter()
    transfer_counts = {ticker: Counter() for ticker in transfers}
    discarded = []
    chosen = {}
    output = StringIO()
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(['date', 'ticker', 'cusip', 'price_usd', 'source', 'cta_primary_line'])
    for ticker, day in sorted(expected):
        key = (ticker, day)
        line = ''
        if ticker == 'DASH':
            price, source = dash[key], 'NASDAQ_DAILY_CLOSE'
        elif ticker in transfers and day < transfers[ticker]['first_nasdaq_session']:
            price, line = cta[key]
            source = 'CTA_NYSE_PRIMARY_CLOSE'
            if key in nocp:
                discarded.append({'ticker': ticker, 'date': day, 'returned_nocp_usd': str(nocp[key]),
                                  'cta_nyse_primary_usd': str(price)})
        else:
            price, source = nocp[key], 'NASDAQ_NOCP'
        chosen[key] = price
        counts[source] += 1
        if ticker in transfers:
            transfer_counts[ticker][source] += 1
            writer.writerow([day, ticker, transfers[ticker]['cusip'], price, source, line])

    boundaries = {}
    for ticker, spec in transfers.items():
        first = spec['first_nasdaq_session']
        previous = days[days.index(first) - 1]
        left, right = chosen[ticker, previous], chosen[ticker, first]
        boundaries[ticker] = {
            'last_nyse': [previous, str(left)],
            'first_nasdaq': [first, str(right)],
            'close_to_close_percent': str(((right / left - 1) * 100).quantize(Decimal('0.000001'))),
        }
    summary = {
        'protocol_sha256': sha256(protocol_bytes).hexdigest(),
        'first_session': days[0],
        'last_session': days[-1],
        'sessions': len(days),
        'symbols': len(symbols),
        'original_nocp_quotes': len(nocp),
        'combined_price_keys': len(chosen),
        'counts_by_source': dict(counts),
        'transfer_counts': transfer_counts,
        'pre_listing_nocp_quotes_excluded': discarded,
        'transfer_boundaries': boundaries,
    }
    return {'result.json': json.dumps(summary, indent=2) + '\n', 'transfers.csv': output.getvalue()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-archive', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, result in calculate(args.source_archive).items():
        path = HERE / name
        if args.check:
            if path.read_bytes() != result.encode():
                raise SystemExit(f'{name} differs')
        else:
            path.write_bytes(result.encode())
        print(f'{name}: OK')


if __name__ == '__main__':
    main()
