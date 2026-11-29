#!/usr/bin/env python3
"""Повтор единственного зафиксированного пилота с проверкой входа и квитанции Q."""
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / 'auction_itch_development' / 'verification.json'
SYMBOLS = ('AAPL', 'MSFT', 'NVDA', 'AMZN')
SHA = 'ef03df46a27e6bda4dead017f84c2e3979df7211f02c7868b51d53fceb99c689'
SIZE = 3524013057


def hms(ns):
    seconds, nano = divmod(ns, 10**9)
    return f'{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}.{nano:09d}'


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: python3 run.py /path/to/archive.gz /path/to/events.csv')
    archive = Path(sys.argv[1])
    events_path = Path(sys.argv[2])
    if events_path.resolve() == archive.resolve():
        raise ValueError('output must not overwrite archive')
    if archive.stat().st_size != SIZE:
        raise ValueError('archive size mismatch')
    digest = hashlib.sha256()
    with archive.open('rb') as src:
        for block in iter(lambda: src.read(8 * 1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != SHA:
        raise ValueError('archive SHA-256 mismatch')
    old = json.loads(OLD.read_text())['primary_itch']
    if old['archive_bytes'] != SIZE or old['archive_sha256'] != SHA:
        raise ValueError('previous input receipt mismatch')
    expected = [old['targets'][name][0] for name in SYMBOLS]
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        executable = Path(tmp) / 'extract'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(HERE / 'extract.c'), '-lz', '-o', str(executable)], check=True)
        output = subprocess.check_output([str(executable), str(archive),
                                         *(str(q['time_ns_since_midnight']) for q in expected)], text=True)
    data = json.loads(output)
    if data['records'] != old['framing']['messages'] or data['uncompressed_bytes'] != old['framing']['decompressed_bytes']:
        raise ValueError('full-file counts mismatch previous receipt')
    if len(data['symbols']) != len(expected):
        raise ValueError('symbol count mismatch')
    table = io.StringIO(newline='')
    writer = csv.writer(table, lineterminator='\n')
    writer.writerow(('symbol', 'locate', 'time_ns', 'paired_shares', 'imbalance_shares', 'direction', 'reference_price_raw_1e4', 'raw_50_bytes_hex'))
    total_events = 0
    for row, q in zip(data['symbols'], expected):
        observed = row['q']
        actual = (row['symbol'], row['locate'], observed['time_ns'], observed['shares'], observed['price_raw_1e4'], observed['match_id'])
        target = (q['locate'], q['time_ns_since_midnight'], q['shares'], q['price_raw_1e4'], q['match_id'])
        if actual[1:] != target:
            raise ValueError(f'Q mismatch for {row["symbol"]}')
        events = row.pop('events')
        if len(events) != row['count_i_before_q']:
            raise ValueError('event count mismatch')
        for event in events:
            writer.writerow((row['symbol'], row['locate'], event['time_ns'], event['paired_shares'],
                             event['imbalance_shares'], event['direction'], event['reference_price_raw_1e4'], event['raw_hex']))
        total_events += len(events)
        observed['time_et'] = hms(observed['time_ns'])
        for key in ('at_1555', 'at_155955', 'last_before_q'):
            event = row[key]
            if event is None:
                continue
            event.pop('raw_hex')
            event['time_et'] = hms(event['time_ns'])
            event['ns_before_q'] = observed['time_ns'] - event['time_ns']
            event['reference_minus_q_price_raw_1e4'] = event['reference_price_raw_1e4'] - observed['price_raw_1e4']
            event['paired_minus_q_shares'] = event['paired_shares'] - observed['shares']
    if tuple(row['symbol'] for row in data['symbols']) != SYMBOLS:
        raise ValueError('symbol order mismatch')
    data['source'] = {'date': '2019-12-30', 'archive_bytes': SIZE, 'archive_sha256': SHA,
                      'description': 'Nasdaq TotalView-ITCH 5.0, closing cross, development sample'}
    payload = table.getvalue().encode('ascii')
    data['events'] = {'rows': total_events, 'sha256': hashlib.sha256(payload).hexdigest(),
                      'content': 'selected I messages strictly before Q, raw 50-byte hex and decoded fields'}
    events_path.write_bytes(payload)
    data['selection'] = {'symbols': SYMBOLS, 'strictly_before_q': True,
                         'snapshots': ['last I at or before 15:55:00 ET', 'last I at or before 15:59:55 ET', 'last I strictly before Q']}
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
