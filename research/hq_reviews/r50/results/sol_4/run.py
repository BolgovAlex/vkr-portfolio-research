"""Затраты от сигнала, разность объемов и пороги дополнительных расходов"""

import argparse
import csv
import json
import sys
from pathlib import Path

# При запуске Python -I по пути добавить корень для импорта собственного пакета
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r50.results.sol_4.inputs import BASE, SCOPE, Sources, Stop, read_inputs
from research.hq_reviews.r50.results.sol_4.pair_costs import analyze_pairs
from research.hq_reviews.r50.results.sol_4.shortfall import SHORTFALL_FIELDS, measure_trade, shortfall_summaries
from research.hq_reviews.r50.results.sol_4.thresholds import analyze_thresholds


LIMITS = {
    'base_commit': BASE, 'scope': SCOPE, 'submission': 'STOP', 'transition_02_03': 'STOP', 's09_m2': 'STOP',
    'actual_execution': 'UNKNOWN', 'order_book_slippage': 'UNKNOWN', 'actual_spendable_cash': 'UNKNOWN',
    'slots_not_granted': 72, 'market_requests': 0, 'new_observations': 0,
}


def write_csv(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **details):
    (out / 'status.json').write_text(json.dumps({**LIMITS, **details}, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def run_all(sources, out):
    panel, trades = read_inputs(sources)
    fills = [measure_trade(row) for row in trades]
    tables = {'shortfall.csv': (SHORTFALL_FIELDS, fills), **shortfall_summaries(fills),
              **analyze_pairs(fills), **analyze_thresholds(panel, fills)}
    for name, (fields, rows) in tables.items():
        write_csv(out, name, fields, rows)
    execution_issues = {(row['execution'], row['security_id']) for row in fills}
    write_status(out, status='PASS', panel_rows=sum(len(book) for book in panel.values()), executions=len(fills),
                 trade_dates=sorted({row['execution'] for row in fills}), execution_issue_keys=len(execution_issues))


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
