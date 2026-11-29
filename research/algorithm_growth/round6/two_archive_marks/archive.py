"""Build or verify retained excerpts of pinned Nasdaq-history CSV files."""

from argparse import ArgumentParser
from datetime import datetime
from hashlib import sha256
import csv
import gzip
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
SCOPE = HERE / 'scope.csv'
CAPTURE = HERE / 'archive.jsonl.gz'
REF = '0352380b59129a878249aedbb1723696c893f920'
URL = f'https://raw.githubusercontent.com/dieperdev/nasdaq-stock-data/{REF}/data/'
COLUMNS = ['Date', 'Close', 'Volume', 'Open', 'High', 'Low']


def scope():
    with SCOPE.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len({row['ticker'] for row in rows}) == len({row['security_id'] for row in rows})
    return {row['ticker']: row for row in rows}


def capture(raw, ticker, nominal_from):
    body = (raw / f'{ticker}.csv').read_bytes()
    records = csv.reader(body.decode('utf-8-sig').splitlines())
    assert next(records) == COLUMNS
    retained = []
    for number, row in enumerate(records, start=2):
        day = datetime.strptime(row[0], '%m/%d/%Y').date().isoformat()
        if nominal_from <= day <= '2021-12-31':
            retained.append([number, day, row[1].removeprefix('$'), row[2].replace(',', '')])
    assert len(retained) == len({row[1] for row in retained})
    return {'ticker': ticker, 'url': URL + ticker + '.csv', 'bytes': len(body),
            'sha256': sha256(body).hexdigest(), 'close_and_volume': retained}


def pack(raw):
    lines = [json.dumps(capture(raw, ticker, identity['nominal_from']), ensure_ascii=False,
                        sort_keys=True, separators=(',', ':')) + '\n'
             for ticker, identity in scope().items()]
    return gzip.compress(''.join(lines).encode('utf-8'), mtime=0)


def entries():
    documents = [json.loads(line) for line in gzip.decompress(CAPTURE.read_bytes()).splitlines()]
    assert [row['ticker'] for row in documents] == list(scope())
    for row in documents:
        assert row['url'] == URL + row['ticker'] + '.csv'
        assert row['bytes'] > 0 and len(row['sha256']) == 64
    return documents


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = pack(args.raw)
    if args.check:
        assert CAPTURE.read_bytes() == payload
    else:
        CAPTURE.write_bytes(payload)


if __name__ == '__main__':
    main()
