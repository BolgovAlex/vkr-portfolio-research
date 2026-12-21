"""Independently match released cutoff rows and receipts against the raw pairs."""
import csv
from decimal import Decimal
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
import sys
from zipfile import ZipFile


def main(work):
    receipts = json.loads((work / 'output/source_receipts.json').read_text(encoding='utf-8'))
    assert len(receipts) == 3 and {row['symbol'] for row in receipts} == {'AMZN', 'INTC', 'MSFT'}
    with (work / 'output/coverage.csv').open(newline='', encoding='utf-8') as file:
        coverage = list(csv.DictReader(file))
    for receipt in receipts:
        symbol = receipt['symbol']
        audit = {}
        for row in coverage:
            if row['symbol'] != symbol:
                continue
            for role in ('signal', 'arrival'):
                key = int(row[f'{role}_bound_ns']) * 1000
                value = (int(row[f'{role}_row']), int(row[f'{role}_age_ps']), row[f'{role}_pair_sha256'])
                assert audit.setdefault(key, value) == value
        assert len(audit) == 36
        future = iter(sorted(audit))
        bound = next(future, None)
        with ZipFile(work / 'cache' / f'{symbol}.zip') as archive:
            message, orderbook = [next(x for x in archive.namelist() if x.endswith(f'_{kind}_10.csv'))
                                  for kind in ('message', 'orderbook')]
            msg_hash, book_hash, prefix_msg_hash, prefix_book_hash = [sha256() for _ in range(4)]
            prev = None
            paired = prefix_rows = halts = equal_times = subns = 0
            with archive.open(message) as messages, archive.open(orderbook) as books:
                for paired, (ml, bl) in enumerate(zip_longest(messages, books), 1):
                    assert ml is not None and bl is not None
                    msg_hash.update(ml)
                    book_hash.update(bl)
                    time, kind, *_ = ml.split(b',')
                    assert len(time.partition(b'.')[-1]) <= 12
                    scaled = Decimal(time.decode()) * 10**12
                    ps = int(scaled)
                    assert scaled == ps
                    if prev:
                        assert prev[1] <= ps
                        equal_times += int(prev[1] == ps)
                    subns += int(len(time.partition(b'.')[-1]) > 9)
                    halts += int(kind == b'7')
                    while bound is not None and bound <= ps:
                        n, pt, pm, pb = prev
                        assert (n, bound - pt, sha256(pm + b'\0' + pb).hexdigest()) == audit[bound]
                        bound = next(future, None)
                    if ps < receipt['prefix_bound_ns'] * 1000:
                        prefix_msg_hash.update(ml)
                        prefix_book_hash.update(bl)
                        prefix_rows += 1
                    prev = paired, ps, ml, bl
        assert paired == receipt['events'] and bound is None and prefix_rows == receipt['prefix_rows']
        assert halts == receipt['halt_book_copy_checks']
        fields = ('message_sha256', 'book_sha256', 'prefix_message_sha256', 'prefix_book_sha256')
        for field, hashed in zip(fields, (msg_hash, book_hash, prefix_msg_hash, prefix_book_hash)):
            assert receipt[field] == hashed.hexdigest(), f'{symbol} {field}'
        print(symbol, 'PASS pair count', paired, 'cutoffs', len(audit), 'prefix records', prefix_rows,
              'same-time adjacent pairs', equal_times, 'times beyond 9 decimal places', subns,
              'halt events', halts)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: review_scan.py WORK')
    main(Path(sys.argv[1]))
