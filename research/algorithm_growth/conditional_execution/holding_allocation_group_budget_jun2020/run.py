"""Повторить групповое правило на последнем заранее заданном состоянии P2."""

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
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget_transfer import run as p11


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '96e502702072d7b793dabc577d6df40590687a805d8574f6be0200075fd2296d'
checked_json = p11.checked_json


def frozen_inputs(protocol):
    p2_dir = HERE.parent / 'holding_allocation_growth_floor'
    p1_dir = HERE.parent / 'holding_allocation_transfer'
    plans = {
        'p10': checked_json(p10.HERE / 'protocol.json', protocol['p10_protocol_sha256']),
        'p11': checked_json(p11.HERE / 'protocol.json', protocol['p11_protocol_sha256']),
        'p2': checked_json(p2_dir / 'protocol.json', protocol['p2_protocol_sha256']),
    }
    previous = {tag: checked_json(folder / 'result.json', protocol[f'{tag}_result_sha256'])
                for tag, folder in (('p10', p10.HERE), ('p11', p11.HERE), ('p2', p2_dir))}
    for tag, module in (('p10', p10), ('p11', p11)):
        p10.p7.checked(Path(getfile(module)), protocol[f'{tag}_runner_sha256'])
    p10.p7.checked(Path(getfile(p10.p2_solver)), protocol['p2_solver_sha256'])
    lock = checked_json(p2_dir / 'input_checksums.json', protocol['p2_input_checksums_sha256'])
    case = protocol['case_id']
    raw = checked_json(p2_dir / f'{case}.json', protocol['input_sha256'])
    with np.load(BytesIO(p10.p7.checked(p2_dir / f'{case}_law.npz', protocol['law_sha256'])), allow_pickle=False) as archive:
        assert archive.files == ['block_returns']
        law = archive['block_returns']

    for tag, result in previous.items():
        assert result['protocol_sha256'] == protocol[f'{tag}_protocol_sha256']
    assert previous['p2']['input_checksums_sha256'] == protocol['p2_input_checksums_sha256']
    assert lock[case] == {'inputs': protocol['input_sha256'], 'law': protocol['law_sha256']}
    assert plans['p10']['design_paths'] == plans['p11']['design_paths'] == protocol['design_paths'] == plans['p2']['selection_paths'] == 768
    outcomes = {tag: previous[tag]['evaluation']['passes_all_masks'] for tag in ('p10', 'p11')}
    assert outcomes == {'p10': False, 'p11': True}
    ordered = sorted(previous['p2']['cases'], key=lambda row: row['signal'])
    assert [row['id'] for row in ordered] == [plans['p10']['case_id'], plans['p11']['case_id'], case]
    p2_case = ordered[-1]
    assert p2_case['role'] == 'chronological_replication'
    assert raw['signal'] == p2_case['signal'] == protocol['signal'] and raw['execution'] == protocol['execution']
    assert raw['law_sha256'] == protocol['law_sha256']
    scenario = raw['scenario']
    assert (scenario['horizon_sessions'], scenario['block_sessions'], scenario['chunk_paths']) == (252, 21, 256)
    assert p2_case['evaluation_seed'] == scenario['evaluation_seed_native'] + plans['p2']['evaluation_seed_offset']

    orders = raw['orders']
    names = [row['security_id'] for row in orders]
    marks = [D(row['mark_usd']) for row in orders]
    limits = [D(row['limit_usd']) for row in orders]
    original = [row['quantity'] for row in orders]
    nav = D(raw['capital_usd'])
    assert nav == D(raw['settled_cash_usd']) == D(protocol['nav_usd']) and raw['fee_bps'] == protocol['fee_bps']
    fee = D(raw['fee_bps']) / 10000
    costs = [limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)]
    assert len(set(names)) == len(names) == 204 and law.shape == (232, len(names))
    assert np.isfinite(law).all() and (law > -1).all() and min(marks) > 0 and min(costs) >= 0
    assert all(type(q) is int and q > 0 for q in original)
    baseline = [3 * q // 4 for q in original]
    positive = {key: q for key, q in zip(names, baseline, strict=True) if q}
    assert p10.p7.canonical_hash(positive) == protocol['baseline_positive_lots_sha256'] == raw['baseline_positive_lots_sha256']
    assert positive == p2_case['packages']['uniform']['positive_lots']
    maximum = max(q * mark for q, mark in zip(baseline, marks, strict=True))
    optimization = p2_case['growth_floor_optimization']
    assert F(nav) == F(optimization['nav'])
    assert maximum == D('109.80') and F(maximum) == F(optimization['maximum_name_marked_exposure'])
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
    p1 = checked_json(p1_dir / 'result.json', plans['p10']['p1_result_sha256'])
    prior_cases = [(ordered[0], checked_json(p1_dir / 'input.json', plans['p10']['input_sha256'])['scenario']),
                   (ordered[1], checked_json(p2_dir / 'dec2019.json', lock['dec2019']['inputs'])['scenario'])]
    data = p10.Source(names, marks, limits, costs, original, baseline, caps, nav, fee, law, scenario, groups, budgets, p1, p2_case)
    return data, raw['archive_selection_digest'], plans, prior_cases, outcomes


def select(protocol, data, archive_selection_hash):
    selected = p11.select(protocol, data, archive_selection_hash)
    return {**selected, 'protocol_sha256': PROTOCOL_SHA256}


def earlier_draws(data, plans, prior_cases):
    keys, seeds = p11.prior_draws(data, plans['p10'], plans['p2'])
    old_schedule = []
    p11_sample = plans['p11']['evaluation']
    p11_seeds = list(range(p11_sample['first_seed'], p11_sample['last_seed'] + 1))
    assert p10.p7.canonical_hash(p11_seeds) == p11_sample['seed_schedule_sha256']
    old_schedule.extend((seed, p11_sample['chunk_paths']) for seed in p11_seeds)
    for case, scenario in prior_cases:
        old_schedule.append((scenario['selection_seed'], plans['p2']['selection_paths']))
        chunk = scenario['chunk_paths']
        assert case['evaluation_paths'] % chunk == 0
        for first in (scenario['evaluation_seed_native'], case['evaluation_seed']):
            old_schedule.extend((first + i, chunk) for i in range(case['evaluation_paths'] // chunk))
    for seed, count in old_schedule:
        seeds.add(seed)
        starts = np.random.default_rng(seed).integers(0, len(data.law), (count, 12))
        keys.update(p10.p7.row_keys(starts))
    return keys, seeds


def evaluate(protocol, data, selected, plans, prior_cases):
    excluded = earlier_draws(data, plans, prior_cases)
    # Сохраняем оценку P10, подставляя только расписание уже использованных индексов
    with patch.object(p10, 'excluded_draws', return_value=excluded):
        assessment = p10.evaluate(protocol, data, selected)
    return {**assessment, 'excluded_previous_block_sequences': len(excluded[0]), 'excluded_previous_seeds': len(excluded[1])}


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
        data, digest, plans, prior_cases, outcomes = frozen_inputs(protocol)
        if args.select:
            body = p10.payload(select(protocol, data, digest))
            if selection_path.exists() and selection_path.read_bytes() != body:
                raise ValueError('Повтор выбора отличается от зафиксированного')
            selection_path.write_bytes(body)
        else:
            if not args.selection_sha256:
                parser.error('Для оценки нужен SHA256 заранее записанного выбора')
            locked = p10.p7.checked(selection_path, args.selection_sha256)
            if args.check:
                assert p10.payload(select(protocol, data, digest)) == locked
            selected = json.loads(locked)
            assert selected['protocol_sha256'] == PROTOCOL_SHA256
            assessment = evaluate(protocol, data, selected, plans, prior_cases) if selected['status'] == 'distinct_package' else None
            body = p10.payload({'protocol_sha256': PROTOCOL_SHA256, 'selection_sha256': args.selection_sha256,
                                'preflight_protocol_sha256': protocol['preflight_protocol_sha256'],
                                'previous_case_outcomes': outcomes, 'selection_status': selected['status'], 'evaluation': assessment})
            if args.check:
                assert result_path.read_bytes() == body
            else:
                result_path.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
