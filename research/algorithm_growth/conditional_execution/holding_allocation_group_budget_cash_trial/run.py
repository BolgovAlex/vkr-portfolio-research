"""Проверить прежний групповой отбор на денежном состоянии P5."""

from argparse import ArgumentParser
from decimal import Decimal as D
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import run as p4
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import run as p10


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = 'ee03f2a5236be9a82884e4d6f0fbc70f9065cebd57e3e0a1b85db232b4214af6'


def checked_json(path, expected):
    return json.loads(p10.p7.checked(path, expected))


def array_hash(value):
    return sha256(value.astype('<f8', copy=False).tobytes()).hexdigest()


def frozen_inputs(protocol):
    assert Path.cwd().name == f'vkr-portfolio-research-{protocol["native_source_snapshot"]}'
    p5_dir = HERE.parent / 'holding_allocation_lot_budget'
    p14_dir = HERE.parent / 'holding_allocation_group_budget_cash_feasibility'
    source_plan = checked_json(p4.HERE / 'protocol.json', protocol['p4_protocol_sha256'])
    source = checked_json(p4.HERE / 'result.json', protocol['p4_result_sha256'])
    p5 = checked_json(p5_dir / 'result.json', protocol['p5_result_sha256'])
    p14_plan = checked_json(p14_dir / 'protocol.json', protocol['p14_protocol_sha256'])
    p14 = checked_json(p14_dir / 'result.json', protocol['p14_result_sha256'])
    p10_plan = checked_json(p10.HERE / 'protocol.json', protocol['p10_protocol_sha256'])
    for tag, module in (('p4_runner', p4), ('p10_runner', p10), ('p2_solver', p10.p2_solver)):
        p10.p7.checked(Path(getfile(module)), protocol[f'{tag}_sha256'])

    assert source['status'] == 'complete' and source['protocol_sha256'] == protocol['p4_protocol_sha256']
    assert p5['status'] == 'admitted' and p5['source_result_sha256'] == protocol['p4_result_sha256']
    assert p14['status'] == 'distinct_package_exists' and p14['protocol_sha256'] == protocol['p14_protocol_sha256']
    assert p14['p5_result_sha256'] == p14_plan['p5_result_sha256'] == protocol['p5_result_sha256']
    assert p5['signal'] == protocol['signal'] == str(p4.FIRST)
    assert p5['execution'] == protocol['execution_reference'] == source['source']['execution_pairs'][protocol['signal']]
    nav, fee = D(protocol['nav_and_settled_cash_usd']), D(protocol['fee_bps']) / 10000
    assert nav == D(p5['money']['starting_nav_usd']) == D(p5['money']['settled_cash_usd']) and p5['money']['fee_bps'] == protocol['fee_bps']
    model = protocol['model']
    assert source['source']['regime'] == model['regime'] and source['source']['access'] == model['access']
    assert model['design_paths'] == p10_plan['design_paths'] == 768

    rows = p5['rounding']['orders']
    names = [row['security_id'] for row in rows]
    assert len(set(names)) == model['law_columns'] == len(names) == 63
    assert p10.p7.canonical_hash(names) == model['ordered_names_sha256']
    marks = [D(row['signal_mark_usd']) for row in rows]
    limits = [D(row['limit_usd']) for row in rows]
    original = [row['native_lots'] for row in rows]
    baseline = [row['budget_lots'] for row in rows]
    positive = {key: q for key, q in zip(names, baseline, strict=True) if q}
    assert len(positive) == 55 and p10.p7.canonical_hash(positive) == protocol['p5_positive_lots_sha256']
    assert positive == p14['p5_baseline']['positive_lots']
    original_by_name = {key: (mark, limit, q) for key, mark, limit, q in zip(names, marks, limits, original, strict=True)}
    assert original_by_name == {row['security_id']: (D(row['signal_mark_usd']), D(row['limit_usd']), row['native_lots'])
                                for row in source['first_admission']['names']}
    max_marked = max(mark * q for mark, q in zip(marks, baseline, strict=True))
    assert max_marked == D(p14['maximum_marked_name_usd']) == D('47.31')
    caps = [min(q, int(max_marked // mark)) for q, mark in zip(original, marks, strict=True)]
    p14_caps = {row['security_id']: row['global_cap'] for group in p14['groups'].values() for row in group['orders']}
    assert dict(zip(names, caps, strict=True)) == p14_caps
    assert all(0 <= q <= cap for q, cap in zip(baseline, caps, strict=True))
    costs = [limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)]
    assert min(marks) > 0 and min(costs) >= 0
    assert sum(q * limit * (1 + fee) for q, limit in zip(baseline, limits, strict=True)) == D(p5['money']['reserved_usd'])

    ranking = sorted(range(len(names)), key=lambda i: (marks[i] * original[i], names[i]))
    half = len(names) // 2
    small, large = p10.GROUPS
    groups = {small: ranking[:half], large: ranking[half:], 'all': list(range(len(names)))}
    budgets = {tag: sum((baseline[i] * marks[i] for i in cols), D(0)) for tag, cols in groups.items()}
    for tag in p10.GROUPS:
        expected, cols = protocol['groups'][tag], groups[tag]
        assert len(cols) == expected['name_count'] and budgets[tag] == D(expected['marked_budget_usd']) == D(p14['groups'][tag]['target_usd'])
        assert p10.p7.canonical_hash(sorted(names[i] for i in cols)) == expected['sorted_ids_sha256']
        assert [names[i] for i in cols] == [row['security_id'] for row in p14['groups'][tag]['orders']]
    assert budgets['all'] == D(protocol['marked_budget_usd'])

    tape, _, windows, _, config, rule, _, _, selection_seeds, evaluation_seeds, evidence = p4.inputs(source_plan)
    assert evidence == source['source']
    prices = {key: D(str(value)) for key, value in
              tape[2][p4.FIRST].set_index('security_id').close_nominal_candidate_usd.items()}
    assert all(prices[key] == mark for key, mark in zip(names, marks, strict=True))
    roster, history = windows[p4.FIRST]
    full_law = p4.GATE.replay.blocks(history, rule, recent=False)
    columns = [roster.index(key) for key in names]
    law = full_law[:, columns]
    assert law.shape == (model['law_rows'], model['law_columns']) and np.isfinite(law).all() and (law > -1).all()
    assert array_hash(full_law) == model['full_law_sha256'] == p5['scenario']['law_sha256']
    assert array_hash(law) == model['subset_law_sha256']
    assert selection_seeds[p4.FIRST] == model['design_seed'] == p5['scenario']['selection_seed']
    assert evaluation_seeds[p4.FIRST] == model['p5_independent_seed'] == p5['scenario']['evaluation_seed']
    assert config['evaluation_paths'] == model['p5_independent_paths'] and config['selection_paths'] == model['design_paths']
    assert config['block_sessions'] == model['block_sessions'] and config['sessions_per_year'] == model['block_sessions'] * model['blocks_per_path']
    assert source['scenarios'][protocol['signal']] == p5['scenario']
    data = p10.Source(names, marks, limits, costs, original, baseline, caps, nav, fee, law, p5['scenario'], groups, budgets, {}, {})
    return data, history[:, columns]


def select(protocol, data, history):
    model = protocol['model']
    factors, starts = p4.GATE.replay.s06_paths.path_factors(history, data.law, model['block_sessions'],
                                                          model['blocks_per_path'], model['design_paths'], model['design_seed'])
    assert p4.GATE.ledger_hash(starts.tolist()) == model['design_start_indices_sha256'] == data.source_scenario['selection_sha256']
    design_net = factors[:, -1, :] - 1 - np.array([float(cost / mark) for cost, mark in zip(data.costs, data.marks, strict=True)])
    covariance = np.cov(data.law, rowvar=False, ddof=1)
    groups = {}
    for tag in p10.GROUPS:
        try:
            groups[tag] = p10.group_mixtures(data, tag, covariance, design_net)
        except (RuntimeError, ValueError) as error:
            return {'protocol_sha256': PROTOCOL_SHA256, 'status': 'blocked_p2_group_solver', 'group': tag,
                    'reason': str(error), 'certified_groups': groups}
    lots, receipt = p10.choose_pairs(data, groups, covariance, design_net)
    selected = {key: q for key, q in zip(data.names, lots, strict=True) if q}
    return {'protocol_sha256': PROTOCOL_SHA256, 'groups': groups, **receipt,
            'design_start_indices_sha256': model['design_start_indices_sha256'],
            'positive_lots': selected, 'positive_lots_sha256': p10.p7.canonical_hash(selected)}


def earlier_draws(protocol, law_rows):
    model, sample = protocol['model'], protocol['evaluation']
    chunk, blocks = sample['chunk_paths'], sample['blocks_per_path']
    count, remainder = divmod(model['p5_independent_paths'], chunk)
    assert remainder == 0 and blocks == model['blocks_per_path'] == 12
    schedule = [(model['design_seed'], model['design_paths'])]
    schedule.extend((model['p5_independent_seed'] + i, chunk) for i in range(count))
    starts = [np.random.default_rng(seed).integers(0, law_rows, (paths, blocks)) for seed, paths in schedule]
    assert p4.GATE.ledger_hash(starts[0].tolist()) == model['design_start_indices_sha256']
    return set().union(*(p10.p7.row_keys(part) for part in starts)), {seed for seed, _ in schedule}


def evaluate(protocol, data, selected):
    previous = earlier_draws(protocol, len(data.law))
    with patch.object(p10, 'excluded_draws', return_value=previous):
        result = p10.evaluate(protocol, data, selected)
    return {**result, 'excluded_previous_block_sequences': len(previous[0]), 'excluded_previous_seeds': len(previous[1])}


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--select', action='store_true')
    mode.add_argument('--evaluate', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--selection-sha256')
    args = parser.parse_args()
    protocol = checked_json(HERE / 'protocol.json', PROTOCOL_SHA256)
    selection_path, result_path = HERE / 'selection.json', HERE / 'result.json'
    with threadpool_limits(limits=1, user_api='blas'):
        data, history = frozen_inputs(protocol)
        if args.select:
            body = p10.payload(select(protocol, data, history))
            if selection_path.exists() and selection_path.read_bytes() != body:
                raise ValueError('Повтор выбора отличается от зафиксированного')
            selection_path.write_bytes(body)
        else:
            if not args.selection_sha256:
                parser.error('Для оценки нужен SHA256 заранее записанного выбора')
            locked = p10.p7.checked(selection_path, args.selection_sha256)
            if args.check:
                assert p10.payload(select(protocol, data, history)) == locked
            selected = json.loads(locked)
            assert selected['protocol_sha256'] == PROTOCOL_SHA256
            assessment = evaluate(protocol, data, selected) if selected['status'] == 'distinct_package' else None
            body = p10.payload({'protocol_sha256': PROTOCOL_SHA256, 'selection_sha256': args.selection_sha256,
                                'selection_status': selected['status'], 'evaluation': assessment})
            if args.check:
                assert result_path.read_bytes() == body
            else:
                result_path.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
