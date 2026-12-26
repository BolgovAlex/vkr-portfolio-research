"""Расходы на входе, пороги покупок и кривые уступок до лимитов"""

import argparse
import csv
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r53.results.sol_4.chart import write_chart
from research.hq_reviews.r53.results.sol_4.curves import analyze_curves
from research.hq_reviews.r53.results.sol_4.inputs import BASE, END_DAY, ENTRY_DAY, SCOPE, Sources, Stop, read_inputs, require
from research.hq_reviews.r53.results.sol_4.purchases import (BOOK_FIELDS, PURCHASE_FIELDS, THRESHOLD_FIELDS, book_summary,
                                                              measure_purchase, threshold_rows)


LIMITS = {
    'base_commit': BASE, 'scope': SCOPE, 'entry': ENTRY_DAY, 'valuation': END_DAY, 'submission': 'STOP',
    'strict_transition': 'STOP', 's09_m2': 'STOP', 'market_execution': 'UNKNOWN', 'order_book_slippage': 'UNKNOWN',
    'order_book_depth': 'UNKNOWN', 'actual_credit': 'UNKNOWN', 'actual_spendable_cash': 'UNKNOWN',
    'training_target_identity': 'UNKNOWN', 'event_completeness': 'UNKNOWN', 'slots_not_granted': 72,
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
    assets, raw_purchases, medians = read_inputs(sources)
    purchases = [measure_purchase(purchase, medians[purchase['security_id']]) for purchase in raw_purchases]
    books = book_summary(purchases)
    for entry in books:
        require(entry['jan_net_micro'] + entry['last_transition_micro'] == entry['observed_net_micro'],
                'last transition does not reconcile to the completed interval', {'model': entry['model']})
    thresholds = threshold_rows(purchases)
    curves = analyze_curves(purchases)
    tables = {'purchases.csv': (PURCHASE_FIELDS, purchases), 'purchase_thresholds.csv': (THRESHOLD_FIELDS, thresholds),
              'book_summary.csv': (BOOK_FIELDS, books), **curves}
    for name, (fields, rows) in tables.items():
        write_csv(out, name, fields, rows)
    write_chart(out / 'cost.svg', curves['cost.csv'][1], curves['pair_cost.csv'][1])
    write_status(out, status='PASS', assets=len(assets), purchases=len(purchases), thresholds=len(thresholds),
                 events_in_window=sum(ENTRY_DAY < asset['ex'] <= END_DAY for asset in assets.values()),
                 max_gap_cents=max(row['gap_cents'] for row in purchases))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    sources = Sources(args.repository)
    exit_status = 0
    try:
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
