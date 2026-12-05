"""Перенести зафиксированное правило P10 на следующий календарный случай P2."""

from argparse import ArgumentParser
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from inspect import getfile
from io import BytesIO
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import run as p10


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '262170ac4d027f18a92191825084fd7c634f7e0604dbf104e7f6ddce62292649'


def checked_json(path, expected):
    return json.loads(p10.p7.checked(path, expected))


def frozen_inputs(protocol):
    p2_dir = HERE.parent / 'holding_allocation_growth_floor'
    p10_plan = checked_json(p10.HERE / 'protocol.json', protocol['p10_protocol_sha256'])
    p10_result = checked_json(p10.HERE / 'result.json', protocol['p10_result_sha256'])
    p2 = checked_json(p2_dir / 'result.json', protocol['p2_result_sha256'])
    p2_plan = checked_json(p2_dir / 'protocol.json', protocol['p2_protocol_sha256'])
    lock = checked_json(p2_dir / 'input_checksums.json', protocol['p2_input_checksums_sha256'])
    case = protocol['case_id']
    raw = checked_json(p2_dir / f'{case}.json', protocol['input_sha256'])
    p10.p7.checked(Path(getfile(p10)), protocol['p10_runner_sha256'])
    p10.p7.checked(Path(getfile(p10.p2_solver)), protocol['p2_solver_sha256'])
    with np.load(BytesIO(p10.p7.checked(p2_dir / f'{case}_law.npz', protocol['law_sha256'])), allow_pickle=False) as archive:
        assert archive.files == ['block_returns']
        law = archive['block_returns']

    assert p10_result['protocol_sha256'] == protocol['p10_protocol_sha256']
    assert p10_result['evaluation']['passes_all_masks'] is False
    assert p10_plan['design_paths'] == protocol['design_paths'] == p2_plan['selection_paths'] == 768
    assert p2['protocol_sha256'] == protocol['p2_protocol_sha256']
    assert p2['input_checksums_sha256'] == protocol['p2_input_checksums_sha256']
    assert lock[case] == {'inputs': protocol['input_sha256'], 'law': protocol['law_sha256']}
    ordered_cases = sorted(p2['cases'], key=lambda row: row['signal'])
    assert ordered_cases[0]['id'] == p10_plan['case_id'] == 'mar2017'
    p2_case = ordered_cases[1]
    assert p2_case['id'] == case and p2_case['role'] == 'development'
    assert raw['signal'] == p2_case['signal'] == protocol['signal'] and raw['execution'] == protocol['execution']
    assert raw['law_sha256'] == protocol['law_sha256']
    scenario = raw['scenario']
    assert (scenario['horizon_sessions'], scenario['block_sessions'], scenario['chunk_paths']) == (252, 21, 256)
    assert p2_case['evaluation_seed'] == scenario['evaluation_seed_native'] + p2_plan['evaluation_seed_offset']

    orders = raw['orders']
    names = [row['security_id'] for row in orders]
    marks = [D(row['mark_usd']) for row in orders]
    limits = [D(row['limit_usd']) for row in orders]
    original = [row['quantity'] for row in orders]
    nav = D(raw['capital_usd'])
    assert nav == D(raw['settled_cash_usd']) == D(protocol['nav_usd']) and raw['fee_bps'] == protocol['fee_bps']
    fee = D(raw['fee_bps']) / 10000
    costs = [limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)]
    assert len(set(names)) == len(names) == 249 and law.shape == (232, len(names))
    assert np.isfinite(law).all() and (law > -1).all() and min(marks) > 0 and min(costs) >= 0
    assert all(type(q) is int and q > 0 for q in original)
    baseline = [3 * q // 4 for q in original]
    positive = {key: q for key, q in zip(names, baseline, strict=True) if q}
    assert p10.p7.canonical_hash(positive) == protocol['baseline_positive_lots_sha256'] == raw['baseline_positive_lots_sha256']
    assert positive == p2_case['packages']['uniform']['positive_lots']
    maximum = max(q * mark for q, mark in zip(baseline, marks, strict=True))
    optimization = p2_case['growth_floor_optimization']
    assert maximum == D('223.20') and F(maximum) == F(optimization['maximum_name_marked_exposure'])
    caps = [min(q, int(maximum // mark)) for q, mark in zip(original, marks, strict=True)]
    assert dict(zip(names, caps, strict=True)) == optimization['lot_caps']

    ordering = sorted(range(len(names)), key=lambda i: (marks[i] * original[i], names[i]))
    midpoint = len(ordering) // 2
    small, large = p10.GROUPS
    groups = {small: ordering[:midpoint], large: ordering[midpoint:], 'all': list(range(len(names)))}
    budgets = {tag: sum((baseline[i] * marks[i] for i in columns), D(0)) for tag, columns in groups.items()}
    for tag in p10.GROUPS:
        entry, columns = protocol['groups'][tag], groups[tag]
        assert len(columns) == entry['names'] and budgets[tag] == D(entry['marked_usd']) > 0
        assert p10.p7.canonical_hash(sorted(names[i] for i in columns)) == entry['sorted_ids_sha256']
    assert budgets['all'] == D(raw['baseline_marked_budget_usd']) == D(p2_case['packages']['uniform']['marked_usd'])
    p1 = checked_json(HERE.parent / 'holding_allocation_transfer/result.json', p10_plan['p1_result_sha256'])
    data = p10.Source(names, marks, limits, costs, original, baseline, caps, nav, fee, law, scenario, groups, budgets, p1, p2_case)
    return data, raw['archive_selection_digest'], p10_plan, p2_plan


def select(protocol, data, source_selection_hash):
    paths, starts = p10.core.terminal_paths(data.law, {'seed': data.source_scenario['selection_seed'],
                                                     'paths': protocol['design_paths'], 'blocks': 12})
    assert p10.core.gate.ledger_hash(starts.tolist()) == source_selection_hash
    design_net = paths - np.array([float(cost / mark) for cost, mark in zip(data.costs, data.marks, strict=True)])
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
            'design_start_indices_sha256': source_selection_hash,
            'positive_lots': selected, 'positive_lots_sha256': p10.p7.canonical_hash(selected)}


def prior_draws(data, p10_plan, p2_plan):
    # Номера блоков сравниваются как упорядоченные последовательности, независимо от даты закона
    keys, seeds = p10.excluded_draws(data, p10_plan)
    earlier_samples = [p10_plan['evaluation']]
    chunks, r = divmod(p2_plan['evaluation_paths'], data.source_scenario['chunk_paths'])
    assert r == 0
    native = data.source_scenario['evaluation_seed_native']
    earlier_samples.append({'first_seed': native, 'last_seed': native + chunks - 1,
                            'chunk_paths': data.source_scenario['chunk_paths']})
    for sample in earlier_samples:
        for seed in range(sample['first_seed'], sample['last_seed'] + 1):
            seeds.add(seed)
            starts = np.random.default_rng(seed).integers(0, len(data.law), (sample['chunk_paths'], 12))
            keys.update(p10.p7.row_keys(starts))
    return keys, seeds


def evaluate(protocol, data, selected, p10_plan, p2_plan):
    previous = prior_draws(data, p10_plan, p2_plan)
    # Оценка P10 переиспользуется с декабрьским архивом исключенных путей
    with patch.object(p10, 'excluded_draws', return_value=previous):
        return p10.evaluate(protocol, data, selected)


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
        data, source_selection_hash, p10_plan, p2_plan = frozen_inputs(protocol)
        if args.select:
            body = p10.payload(select(protocol, data, source_selection_hash))
            if selection_path.exists() and selection_path.read_bytes() != body:
                raise ValueError('Повтор выбора отличается от зафиксированного')
            selection_path.write_bytes(body)
        else:
            if not args.selection_sha256:
                parser.error('Для оценки нужен SHA256 заранее записанного выбора')
            locked = p10.p7.checked(selection_path, args.selection_sha256)
            if args.check:
                assert p10.payload(select(protocol, data, source_selection_hash)) == locked
            selected = json.loads(locked)
            assert selected['protocol_sha256'] == PROTOCOL_SHA256
            assessment = evaluate(protocol, data, selected, p10_plan, p2_plan) if selected['status'] == 'distinct_package' else None
            body = p10.payload({'protocol_sha256': PROTOCOL_SHA256, 'selection_sha256': args.selection_sha256,
                                'preflight_protocol_sha256': protocol['preflight_protocol_sha256'],
                                'p10_result_sha256': protocol['p10_result_sha256'],
                                'selection_status': selected['status'], 'evaluation': assessment})
            if args.check:
                assert result_path.read_bytes() == body
            else:
                result_path.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
