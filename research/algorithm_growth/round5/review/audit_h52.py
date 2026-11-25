"""Recompute H52 exposure matching and validation counts directly from sealed packets."""

import argparse
from collections import Counter
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path

D = Decimal
FRACTIONS = ('0.00', '0.25', '0.50', '0.75', '1.00')
METHODS = ('kelly', 'markowitz')
RISK_PROFILES = ('moderate', 'conservative')
CHOICES = ('joint', 'centered_21', 'calibrated_fixed')


def selected_ratio(row, profile, candidate):
    return (row['selected'][profile][candidate] or '0.00') if candidate in CHOICES[:2] else candidate


def reserve(row, fraction):
    return D(row['dispatch'][fraction]['buy_reservation_at_limits_usd']) / D(row['nav_usd'])


def passed(row, profile, ratio):
    checks = row['validation'][profile]
    return all(value[ratio]['passes'] for value in checks.values())


def verify(rows, recorded):
    scored = [row for row in rows if row['status'] == 'scored']
    calibrates = [row for row in scored if row['split'] == 'calibration']
    compare = [row for row in scored if row['split'] == 'comparison']
    dates = list(dict.fromkeys(row['signal'] for row in rows))
    for row in rows:
        expected = 'calibration' if dates.index(row['signal']) < 8 else 'comparison'
        assert row['split'] == expected
    choices = {}
    for method in METHODS:
        calibration = [row for row in calibrates if row['method'] == method]
        for profile in RISK_PROFILES:
            target = sum(reserve(row, selected_ratio(row, profile, 'joint')) for row in calibration)
            sizing = {ratio: sum(reserve(row, ratio) for row in calibration) for ratio in FRACTIONS}
            fixed = min(FRACTIONS, key=lambda ratio: (abs(sizing[ratio] - target), ratio))
            choices[method, profile] = fixed
            rule = recorded['matched_fixed'][method][profile]
            assert fixed == rule['ratio'] and len(calibration) == rule['calibration_packets']
            assert D(rule['joint_proposed_nav_units']) == target
            assert D(rule['fixed_proposed_nav_units']) == sizing[fixed]
    for method in (*METHODS, 'both'):
        selected = [r for r in rows if method in ('both', r['method']) and r['split'] == 'comparison']
        supported = [r for r in compare if method in ('both', r['method'])]
        metrics = recorded['results'][f'comparison:{method}']
        assert metrics['all_packets'] == len(selected)
        assert metrics['scored_packets'] == len(supported)
        assert metrics['unsupported_statuses'] == dict(Counter(
            r['status'] for r in selected if r['status'] != 'scored'))
        for profile in RISK_PROFILES:
            for rule in (*CHOICES, *(f'fixed_{x}' for x in FRACTIONS)):
                pairs = [(r, selected_ratio(r, profile, {
                    'calibrated_fixed': choices[r['method'], profile],
                }.get(rule, rule.removeprefix('fixed_')))) for r in supported]
                positive = [(r, f) for r, f in pairs if passed(r, profile, f) and reserve(r, f) > 0]
                r = metrics['profiles'][profile][rule]
                assert r['validation_positive'] == len(positive)
                assert r['validation_pass'] == sum(passed(item, profile, f) for item, f in pairs)
                assert D(r['certified_positive_nav_units']) == sum(reserve(item, f) for item, f in positive)
                assert D(r['proposed_nav_units']) == sum(reserve(item, f) for item, f in pairs)
                assert r['positive_rescue_count'] == sum(not passed(item, profile, '1.00') for item, f in positive)
    return {method: {p: choices[method, p] for p in RISK_PROFILES} for method in METHODS}


def main():
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument('--result', type=Path, required=True)
    args = options.parse_args()
    with gzip.open(args.result, 'rt') as f:
        result = json.load(f)
    with localcontext() as money:
        money.prec = 40
        choices = verify(result['packets'], result)
    print(json.dumps({'calibration_choices': choices, 'packet_count': len(result['packets'])}, indent=2))


if __name__ == '__main__':
    main()
