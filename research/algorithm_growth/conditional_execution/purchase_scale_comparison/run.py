"""Сопоставить выбранные лоты с простым резервом на одном сигнале."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.portfolio_policy_pilot.decision import evaluate
from research.algorithm_growth.conditional_execution.portfolio_policy_pilot.run import (
    SAMPLES,
    SAMPLE_COUNTS,
    STATE_FIELDS,
    check_causal_pairs,
    digest,
)
from research.algorithm_growth.conditional_execution.purchase_scale_comparison.controls import (
    fixed_controls,
    matching_intervals,
)


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '919cbba1fd57dfa2484fc6695ef5feec2081be1400f806746e0548e31de514aa'


def comparable_orders(orders):
    return [(key, qty, Decimal(limit)) for key, qty, limit in orders]


def fixed_action(returns, kwargs, orders):
    fixed_batch = evaluate(returns, **{**kwargs, 'orders': orders})['candidates']
    return next(row for row in fixed_batch if row['label'] == 'buy_100_pct')


def paired_growth(selected, control):
    if selected is None:
        return None
    lhs = [row for row in comparable_orders(selected['orders']) if row[1] < 0]
    rhs = [row for row in comparable_orders(control['orders']) if row[1] < 0]
    if lhs != rhs:
        return None
    result = {}
    for mode, value in selected['masks'].items():
        first = value['expected_log_delta']
        second = control['masks'][mode]['expected_log_delta']
        result[mode] = first - second if first is not None and second is not None else None
    return result


def phase(case, design_paths, evaluation_paths):
    kwargs = {name: case[name] for name in STATE_FIELDS}
    design = evaluate(design_paths, **kwargs)
    selected = design['selected']
    evaluation = fixed_action(evaluation_paths, kwargs, selected['orders']) if selected else None
    if evaluation is not None:
        assert comparable_orders(evaluation['orders']) == comparable_orders(selected['orders'])
    reserve = fixed_controls(case['settled_cash'], case['nav'], case['orders'], case['excess_value_usd'], case['fee_bps'])
    strategies = {candidate['label']: candidate['orders'] for candidate in design['candidates'][:-1]}
    strategies.update({name: reserve[name]['orders'] for name in ('fixed_20pct_nav', 'observed_excess')})
    compared = {}
    for name, orders in strategies.items():
        row = fixed_action(evaluation_paths, kwargs, orders)
        compared[name] = {
            'same_orders': evaluation is not None and comparable_orders(row['orders']) == comparable_orders(evaluation['orders']),
            'evaluation': row,
            'selected_minus_control_by_mask': paired_growth(evaluation, row),
        }
    return {
        'excess_value_usd': case['excess_value_usd'],
        'refusal_excess_shares': case['known_refusal_excess_shares'],
        'design': design,
        'evaluation_of_fixed_action': evaluation,
        'reserve_controls': reserve,
        'control_comparison': compared,
    }


def transition(primary_cases, cases, results):
    rows = [results[name] for name in primary_cases]
    verified = [row['evaluation_of_fixed_action'] for row in rows]
    states = []
    for name, candidate in zip(primary_cases, verified, strict=True):
        case = cases[name]
        states.append({'cash': case['settled_cash'], 'nav': case['nav'], 'orders': case['orders'],
                       'selected_orders': candidate['orders'] if candidate is not None else None})
    intervals = matching_intervals(states, cases[primary_cases[0]]['fee_bps'])
    shared_controls = [name for name in rows[0]['control_comparison']
                       if all(row['control_comparison'][name]['same_orders'] for row in rows)]
    verified_actions = all(
        candidate is not None and candidate['admissible']
        and paired_growth(candidate, row['control_comparison']['buy_100_pct']['evaluation']) is not None
        for candidate, row in zip(verified, rows, strict=True)
    )
    changes_orders = not all(row['control_comparison']['buy_100_pct']['same_orders'] for row in rows)
    retains_purchases = any(row is not None and any(qty > 0 for _, qty, _ in row['orders']) for row in verified)
    distinct_from_simple_controls = (not shared_controls and intervals['constant_scale'] is None
                                     and intervals['reserve_fraction_of_nav'] is None)
    return {
        'verified_actions_with_sales': verified_actions,
        'changes_orders': changes_orders,
        'retains_purchases': retains_purchases,
        'matching_controls': shared_controls,
        'matching_continuous_intervals': intervals,
        'annual_comparison_admitted': all((verified_actions, changes_orders, retains_purchases, distinct_from_simple_controls)),
    }


def run(inputs_path, paths_path):
    protocol_file = HERE / 'protocol.json'
    assert digest(protocol_file) == PROTOCOL_SHA256
    protocol = json.loads(protocol_file.read_bytes())
    inputs = json.loads(inputs_path.read_bytes())
    assert inputs['paths_sha256'] == digest(paths_path) and inputs['protocol_sha256'] == PROTOCOL_SHA256
    assert inputs['submitted_package_sha256'] == protocol['submitted_package_sha256']
    assert digest(HERE.parent / 'valuation_only_signal/result.json') == protocol['submitted_package_sha256']
    assert digest(HERE.parent / 'portfolio_policy_pilot/protocol.json') == protocol['rule_protocol_sha256']
    assert inputs['causal_pairs'] == [protocol['causal_pair']]
    cases = {case['id']: case for case in inputs['cases']}
    assert len(cases) == len(inputs['cases']) == 3
    assert set(cases) == {*protocol['primary_cases'], *protocol['causal_pair']}
    results = {}
    with np.load(paths_path, allow_pickle=False) as paths, threadpool_limits(limits=1):
        assert set(paths.files) == {f'{name}_{part}' for name in cases for part in SAMPLES}
        causal = check_causal_pairs(cases, paths, inputs['causal_pairs'])
        for name, case in cases.items():
            assert case['signal'] == protocol['signal'] and case['branch'] == name
            data = {part: paths[f'{name}_{part}'] for part in SAMPLES}
            assert all(data[part].shape == (SAMPLE_COUNTS[part], len(case['names'])) for part in SAMPLES)
            results[name] = phase(case, data['design'], data['evaluation'])
    left, right = protocol['causal_pair']
    assert results[left] == results[right]
    return {
        'protocol_sha256': PROTOCOL_SHA256,
        'inputs_sha256': digest(inputs_path),
        'paths_sha256': inputs['paths_sha256'],
        'checked_causal_pairs': causal,
        'cases': results,
        'transition': transition(protocol['primary_cases'], cases, results),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=HERE / 'inputs.json')
    parser.add_argument('--paths', type=Path, default=HERE / 'terminal_returns.npz')
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.inputs, args.paths)
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        assert args.output.read_bytes() == body
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
