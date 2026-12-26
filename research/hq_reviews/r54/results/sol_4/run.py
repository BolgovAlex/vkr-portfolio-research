"""Доступные цены, последствия поздней редакции и правила фиксации сделки"""

import argparse
import csv
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r54.results.sol_4.bridge import SCOPE
from research.hq_reviews.r54.results.sol_4.inputs import BASE, Sources, Stop, read_inputs, require
from research.hq_reviews.r54.results.sol_4.journal import analyze_journal
from research.hq_reviews.r54.results.sol_4.locks import analyze_locks


PRICE_FIELDS = ('tick', 'security_id', 'version', 'available_tick', 'cents', 'scope')
LIMITS = {
    'base_commit': BASE, 'scope': SCOPE, 'submission': 'STOP', 'strict_transition': 'STOP', 's09_m2': 'STOP',
    'market_execution': 'UNKNOWN', 'order_book_slippage': 'UNKNOWN', 'order_book_depth': 'UNKNOWN',
    'real_availability_time': 'UNKNOWN', 'real_price': 'UNKNOWN', 'actual_credit': 'UNKNOWN',
    'actual_spendable_cash': 'UNKNOWN', 'event_completeness': 'UNKNOWN', 'slots_not_granted': 72,
    'market_requests': 0, 'new_observations': 0,
}


def write_csv(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **details):
    (out / 'status.json').write_text(json.dumps({**LIMITS, **details}, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def run_all(sources, out):
    records, prices, packets, cash = read_inputs(sources)
    price_rows = [{'tick': tick, 'security_id': sid, **row, 'scope': SCOPE}
                  for tick, record in records.items() for sid, row in record.items()]
    tables = {'prices.csv': (PRICE_FIELDS, price_rows), **analyze_journal(packets, prices),
              **analyze_locks(packets, cash, prices)}
    require(len(price_rows) == 380 and len(tables['journal.csv'][1]) == 1640 and len(tables['price_locks.csv'][1]) == 180,
            'output coverage differs from the 20 tick experiment')
    for name, (fields, rows) in tables.items():
        write_csv(out, name, fields, rows)
    write_status(out, status='PASS', ticks=len(records), price_rows=len(price_rows), positions=len(packets),
                 nonzero_orders=sum(row['change'] != 0 for row in packets), strict={'status': 'STOP', 'reason': 'FE_NONSESSION'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--strict', action='store_true', help='сохранить остановку до чтения входов')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    sources = Sources(args.repository)
    exit_status = 0
    try:
        if args.strict:
            write_status(args.out, status='STOP', reason='FE_NONSESSION', inputs_read=0)
        else:
            run_all(sources, args.out)
    except ValueError as error:
        key = error.key if isinstance(error, Stop) else {}
        write_status(args.out, status='STOP', reason=str(error), first_key=key)
        exit_status = 2
    write_csv(args.out, 'input_hashes.csv', ('path', 'sha256'),
              [{'path': path, 'sha256': digest} for path, digest in sorted(sources.hashes.items())])
    return exit_status


if __name__ == '__main__':
    sys.exit(main())
