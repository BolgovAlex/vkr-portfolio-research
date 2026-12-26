"""Ценовые уступки, точные границы эффекта и радиусы смены знака R51"""

import argparse
import csv
import json
import sys
from pathlib import Path

# При запуске Python -I по пути добавить корень для импорта собственного пакета
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r51.results.sol_4.bounds import analyze_bounds
from research.hq_reviews.r51.results.sol_4.concessions import collect_trades, concession_tables, effects_at_fee
from research.hq_reviews.r51.results.sol_4.inputs import (BASE, FEE_BASE_BP, FEE_SENSITIVITY_BP, SCOPE, Sources,
                                                          Stop, read_inputs, require)
from research.hq_reviews.r51.results.sol_4.radii import analyze_radii


LIMITS = {
    'base_commit': BASE, 'scope': SCOPE, 'submission': 'STOP', 'transition_02_03': 'STOP', 's09_m2': 'STOP',
    'actual_execution': 'UNKNOWN', 'order_book_slippage': 'UNKNOWN', 'order_book_depth': 'UNKNOWN', 'actual_credit': 'UNKNOWN',
    'actual_spendable_cash': 'UNKNOWN', 'market_event_completeness': 'UNKNOWN', 'slots_not_granted': 72,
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
    positions, rights_rates, events = read_inputs(sources)
    trades, groups, caps, prices = collect_trades(positions, rights_rates)
    require(len(trades) == 34 and len(caps) == 17, 'trade or common-key coverage differs from R51')
    profiles = {rate: effects_at_fee(trades, rate) for rate in FEE_SENSITIVITY_BP}
    tables = {**concession_tables(trades, groups, caps, prices),
              **analyze_bounds(caps, prices, profiles[FEE_BASE_BP]),
              **analyze_radii(caps, prices, profiles)}
    for name, (fields, rows) in tables.items():
        write_csv(out, name, fields, rows)

    contributions = tables['concessions.csv'][1]
    write_status(out, status='PASS', position_rows=len(positions), trades=len(trades), concession_keys=len(caps),
                 one_book_keys=sum(len(g) == 1 for g in groups.values()), new_right_keys=len(events),
                 fee_sensitivity_bp=list(FEE_SENSITIVITY_BP),
                 positive_trade_effects=sum(row['full_minus_old_micro'] > 0 for row in contributions),
                 single_trade_integer_reversals=sum(row['integer_status'] == 'ATTAINED' for row in contributions))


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
