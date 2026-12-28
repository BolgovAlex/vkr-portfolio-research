"""Run the same nominal S04 controls with the narrowly admitted r4 overlays."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation import s04_r4_aon as aon
from tools.data_foundation import s04_replay_continuity as r2
from tools.data_foundation import s04_replay_r3 as r3
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/evidence_r4'
PROTOCOL = OUT / 'protocol.json'
BASELINE = r3.OUT / 'replay.json'


def inputs_r3(baseline):
    for receipt in [*baseline['inputs'], baseline['code']]:
        path = ROOT / receipt['path']
        assert file_info(path) == receipt, path
    marks, actions, decisions, clocks, releases, tape, halts, trade_keys, universe, files = replay.load_inputs(False)
    marks, _ = r2.extend_positions(marks, actions, tape, halts, trade_keys)
    r2.restore_splits(marks, actions)
    r3.apply_cash(actions, r3.BASE_CASH, previous=True)
    assert r3.apply_cash(actions, r3.FULL_CASH) == baseline['new_cash']
    assert r3.apply_marks(marks, trade_keys, decisions) == baseline['new_marks']
    return marks, actions, decisions, clocks, releases, tape, halts, trade_keys, universe, files


def show_comparison(row, results):
    filled = [item for item in results if item['start'] == row['start']]
    if not filled:
        return None
    return {**row, 'r4_common_daily_marks': min(item['daily_marks'] for item in filled),
            'r4_last_good_session': min(item['last_completed_session'] for item in filled)}


def main():
    parser = ArgumentParser()
    parser.add_argument('--aon-only', action='store_true', help='Run the four previously blocked AON controls')
    args = parser.parse_args()
    baseline = load_json(BASELINE)
    plan = load_json(replay.PROTOCOL)
    inputs = inputs_r3(baseline)
    marks, actions, decisions, clocks, *_ = inputs
    prior = baseline['runs']
    matches = [row for row in prior if row['unknown'] and
               row['unknown']['day'] == '2018-07-31' and row['unknown']['key'] == 'CUSIP.G0408V102']
    assert len(prior) == 32 and len(matches) == 4
    touched = (matches if args.aon_only else prior)

    def run(row):
        return replay.replay(plan, inputs, start=date.fromisoformat(row['start']),
                             policy=row['policy'], bps=row['cost_bps'])

    facts = {}
    rows = []
    with localcontext() as ctx:
        ctx.prec = 40
        reference = matches[0]
        previous, previous_orders, previous_fills, previous_daily = run(reference)
        assert previous == reference
        facts['aon'] = aon.apply_aon(marks, actions, clocks, decisions)
        if not args.aon_only:
            from tools.data_foundation import s04_r4_aph as aph

            facts['aph'] = aph.apply_aph(marks, actions)
        for row in touched:
            after, orders, fills, daily = run(row)
            if row == reference:
                phase_change = date.fromisoformat(facts['aon']['canceled_ex_date'])
                # A signal on or after the edited session can change its orders.
                for left, right in ((previous_orders, orders), (previous_fills, fills), (previous_daily, daily)):
                    assert [item for item in left if item[0] < phase_change] == [
                            item for item in right if item[0] < phase_change]
                assert after['last_completed_session'] >= phase_change.isoformat()
            rows.append(after)
            print(row['start'], row['policy'], row['cost_bps'], after['last_completed_session'], flush=True)
    if args.aon_only:
        comparisons = [{'start': row['start'], 'policy': row['policy'], 'cost_bps': row['cost_bps'],
                        'r3_daily_marks': row['daily_marks'], 'r4_daily_marks': after['daily_marks'],
                        'r3_last_good_session': row['last_completed_session'],
                        'r4_last_good_session': after['last_completed_session']}
                       for row, after in zip(touched, rows, strict=True)]
    else:
        comparisons = [show_comparison(row, rows) for row in baseline['comparisons']]
    result = {'protocol': load_json(PROTOCOL)['id'], 'status': 'conditional_close_controls',
              'aon_only': args.aon_only, 'applied_overlays': facts,
              'comparisons': comparisons, 'runs': rows,
              'full_runs': sum(row['unknown'] is None for row in rows),
              'remaining_stops': dict(Counter(row['unknown']['reason'] for row in rows if row['unknown'])),
              'unchanged_causal_prefix': {'start': reference['start'], 'policy': reference['policy'],
                                          'marks': len(previous_daily), 'orders_batches': len(previous_orders),
                                          'fills': len(previous_fills)},
              'strict_execution_certified': False, 'reserved_outcomes_read': False,
              'inputs': [file_info(path) for path in (BASELINE, PROTOCOL, aon.SOURCE, Path(aon.__file__))],
              'code': file_info(Path(__file__))}
    save_json(OUT / ('aon_control_replay.json' if args.aon_only else 'replay.json'), result)


if __name__ == '__main__':
    main()
