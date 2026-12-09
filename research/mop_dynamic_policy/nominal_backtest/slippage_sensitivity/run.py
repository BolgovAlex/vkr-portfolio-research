"""Compare only expected fill price in order choice while retaining the same risk envelope."""

import argparse
import json
from pathlib import Path

from research.mop_dynamic_policy.nominal_backtest.run import (
    BRANCHES, PREFIX, common_inputs, gate, run_branch, study_scenarios, verify_prefix,
)
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
STANDARD = HERE.parent / 'result.json'
BOOK = 'boosted_risk'


def calculate():
    study = study_scenarios()
    original = load_json(STANDARD)['branches'][BOOK]
    inputs, settings, _, _, _ = common_inputs()
    prefix_inputs, prefix_settings = gate.through(inputs, settings, PREFIX)
    settings_for_branch = BRANCHES[BOOK]
    full = run_branch(BOOK, settings_for_branch, study, inputs, settings, objective_slippage_bps=10)
    prefix = run_branch(BOOK, settings_for_branch, study, prefix_inputs, prefix_settings, objective_slippage_bps=10)
    verify_prefix(full, prefix)
    first = next(iter(original['signals']))
    old = original['signals'][first]
    new = full['signals'][first]
    assert old['nav_usd'] == str(new['nav_usd']) and old['settled_cash_usd'] == str(new['settled_cash_usd'])
    old_risk = {row['name']: row['upper_loss_probability'] for row in old['package_audit']['candidates']}
    new_risk = {row['name']: str(row['upper_loss_probability']) for row in new['package_audit']['candidates']}
    if old_risk != new_risk:
        raise ValueError('Оценка риска изменилась вместе с ценой в цели на одинаковом состоянии')
    return {
        'protocol': file_info(HERE / 'PROTOCOL.md'),
        'code': file_info(Path(__file__)),
        'reference_take': file_info(STANDARD),
        'slippage_bps': 10,
        'initial_signal_identical_upper_risk': new_risk,
        'reference_summary': original['summary'],
        'branch': full | {'prefix_summary': prefix['summary']},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if payload != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Чувствительность к проскальзыванию расходится с result.json\n')
        print('Счет с ценой полезности и риск по лимитам совпали')
    else:
        args.output.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
