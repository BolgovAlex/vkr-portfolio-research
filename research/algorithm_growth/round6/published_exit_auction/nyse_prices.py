"""Verify NYSE daily closing prices for the six MET and DOV auction observations."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from research.algorithm_growth.round6.exit_close_references import run as exits
from tools.data_foundation import s04_r5_quotes as quotes


HERE = Path(__file__).resolve().parent
LISTED = {'DOV': 'CUSIP.260003108', 'MET': 'CUSIP.59156R108'}


def price_for(entry, body, url):
    day, ticker = date.fromisoformat(entry['date']), entry['symbol']
    lines = quotes.retain(day, body, {ticker})
    records = body.splitlines()
    if int(records[-1]) != len(records[1:-1]):
        raise ValueError('Incomplete legacy CTA file')
    record = {'date': str(day), 'url': url, 'lines': lines,
              'retained_sha256': sha256(json.dumps(lines).encode()).hexdigest()}
    rows = quotes.read_rows(record)
    observations = quotes.decode(record, rows, ticker)
    if observations['status'] != 'confirmed_fresh' or observations['cta_suffix']:
        raise ValueError(f'Missing stable regular-way NYSE close for {ticker} on {day}')
    group = {'consolidated': [], 'nyse': []}
    for number, row in rows:
        message = quotes.message(row)
        if message is None:
            continue
        kind, venue, suffix, price, volume, prior, _, sequence = message
        if venue != 'NYSE' or suffix or kind not in {'cons', 'part'}:
            continue
        if prior.strip(' _') or Decimal(price.strip(' _')) != Decimal(observations['close_usd']):
            raise ValueError(f'CTA close versions disagree for {ticker} on {day}')
        group['consolidated' if kind == 'cons' else 'nyse'].append(
            {'line': number, 'sequence': sequence, 'session_shares': int(volume)})
    if set(map(len, group.values())) != {4}:
        raise ValueError(f'Expected four CTA reports per side for {ticker} on {day}')
    volume = int(observations['nyse_volume'])
    if not 0 < entry['primary_auction_shares'] <= volume <= int(observations['cta_volume']):
        raise ValueError(f'Inconsistent auction and session share counts for {ticker} on {day}')
    return {'date': str(day), 'symbol': ticker, 'security_id': entry['security_id'],
            'nyse_daily_close_usd': observations['close_usd'], 'nyse_session_shares': volume,
            'author_closing_auction_shares': entry['primary_auction_shares'],
            'cta_source': {'url': url, 'bytes': len(body), 'sha256': sha256(body).hexdigest()},
            'cta_versions': group}


def audit(raw):
    author = (HERE / 'result.json').read_bytes()
    index = {row['session']: row for row in exits.apa.rows(exits.INDEX)}
    selected = [row for row in json.loads(author)['rows']
                if LISTED.get(row['symbol']) == row['security_id'] and row['primary_auction_shares']]
    if len(selected) != 6:
        raise ValueError('The fixed set of auction observations changed')
    outcomes = []
    for row in selected:
        day = row['date']
        archived = index[day]
        raw_file = raw / archived['published_filename']
        body = raw_file.read_bytes()
        if len(body) != int(archived['file_size_bytes']):
            raise ValueError(f'File size differs from the exchange index for {day}')
        outcomes.append(price_for(row, body, exits.cta.INDEX + archived['published_filename']))
    return {'author_volumes_sha256': sha256(author).hexdigest(), 'primary_venue': 'NYSE',
            'pairs': len(outcomes), 'status_or_fill_records_added': 0, 'rows': outcomes}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = audit(args.raw)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    output = HERE / 'nyse_prices.json'
    if args.check:
        if payload != output.read_text():
            raise SystemExit('NYSE price audit differs')
    else:
        output.write_text(payload)
    print({row['date']: row['nyse_daily_close_usd'] for row in data['rows']})


if __name__ == '__main__':
    main()
