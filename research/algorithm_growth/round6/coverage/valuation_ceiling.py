"""Bound conservative S09 admission when every retained-stock valuation is available."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from research.algorithm_growth.round6.aon_continuity import run as aon
from research.algorithm_growth.round6.extended_exits_2018 import run as early
from research.algorithm_growth.round6.extended_exits_2019 import run as latest
from research.algorithm_growth.round6.extended_exits_2021 import run as late


HERE = Path(__file__).resolve().parent
RESULT = HERE / 'valuation_ceiling.json'
FINAL = latest.HERE / 'result.json'
NON_VALUATION_REQUIREMENTS = ('possible_hold_unresolved_right', 'off_roster_missing_trade_state',
                              'off_roster_missing_reference_for_sale')


def audit():
    protocol, marks, native_moves, settings = aon.coverage_inputs()
    settings['include_missing_hold_marks'] = False
    snapshot = aon.coverage.run(
        aon.ROOT, protocol, valuation_paths=(*marks, aon.MARKS, early.MARKS, late.MARKS, latest.MARKS),
        identity_path=(native_moves, aon.MOVE_TERMS), **settings,
    )
    summary = snapshot['counts_by_layers']['continuity_and_cash']
    keys = summary['unique_missing_keys']
    current = json.loads(FINAL.read_text())
    assert keys['possible_hold_missing_mark'] == current['unique_missing_marks']['possible_hold_missing_mark']['after']
    assert all(summary[name] == sides['after'] for name, sides in current['window_gates'].items())
    windows, overlapping_obstacles = [], Counter()
    for window in snapshot['windows']:
        layer = window['layers']['continuity_and_cash']
        counts = layer['counts']
        obstacles = [key for key in NON_VALUATION_REQUIREMENTS if counts[key]]
        after_marks = layer['entry_support_complete'] and not obstacles
        assert layer['conservative_inventory_support_complete'] == (
            after_marks and counts['possible_hold_missing_mark'] == 0
        )
        if layer['entry_support_complete']:
            overlapping_obstacles.update(obstacles)
        windows.append({
            'origin': window['origin'],
            'entry_support_complete': layer['entry_support_complete'],
            'missing_hold_valuations': counts['possible_hold_missing_mark'],
            'unresolved_non_valuation_checks': {key: counts[key] for key in obstacles},
            'complete_if_daily_valuation_is_restored': after_marks,
        })
    return {
        'coverage_reference_sha256': aon.coverage.digest(FINAL),
        'windows': len(windows),
        'strict_inventory_windows': summary['conservative_inventory_support_complete'],
        'windows_with_complete_entry_support': summary['entry_support_complete'],
        'windows_blocked_at_entry': len(windows) - summary['entry_support_complete'],
        'overlapping_obstacles_among_entry_supported_windows': dict(sorted(overlapping_obstacles.items())),
        'inventory_windows_if_all_daily_valuations_are_restored': sum(
            row['complete_if_daily_valuation_is_restored'] for row in windows
        ),
        'unique_missing_checks': {key: keys[key] for key in ('possible_hold_missing_mark',
                                    'possible_hold_unresolved_right', 'off_roster_missing_trade_state')},
        'per_window': windows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
