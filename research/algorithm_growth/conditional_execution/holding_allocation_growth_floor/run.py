"""Проверить ограничение прогнозного роста при выборе лотов минимальной дисперсии."""

from argparse import ArgumentParser
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import allocate
from research.algorithm_growth.conditional_execution.holding_allocation_growth_floor.constrained import (
    allocate as allocate_with_floor,
)
from research.algorithm_growth.conditional_execution.holding_allocation_transfer.run import paired_comparison, score
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = 'a2b3c130a2996723cb4a4e7e2aa9a5aaba16b1861ad307ccdfaf77934f5d33ba'
INPUT_CHECKSUMS_SHA256 = '83b97dfccca7d1092669df5757e464930824000a9ebe8a61b97ceeb4343d6284'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_case(case, locked):
    tag = case['id']
    if tag == 'mar2017':
        inputs = HERE.parent / 'holding_allocation_transfer/input.json'
        law_path = inputs.with_name('law.npz')
    else:
        inputs, law_path = HERE / f'{tag}.json', HERE / f'{tag}_law.npz'
    assert locked == {'inputs': digest(inputs), 'law': digest(law_path)}
    receipt = json.loads(inputs.read_bytes())
    assert receipt['signal'] == case['signal'] and receipt['law_sha256'] == locked['law']
    with np.load(law_path, allow_pickle=False) as archived:
        assert archived.files == ['block_returns']
        law = archived['block_returns']
    order = receipt['orders']
    assert law.shape == (232, len(order)) and np.isfinite(law).all() and (law > -1).all()
    return receipt, law


def select_packages(case, receipt, law, n_paths):
    nav = D(receipt['capital_usd'])
    cash = D(receipt['settled_cash_usd'])
    assert nav == cash > 0 and receipt['fee_bps'] == 3
    fee = D(receipt['fee_bps']) / 10000
    orders = receipt['orders']
    names = [row['security_id'] for row in orders]
    marks = [D(row['mark_usd']) for row in orders]
    limit_prices = [D(row['limit_usd']) for row in orders]
    costs = [price * (1 + fee) - mark for price, mark in zip(limit_prices, marks, strict=True)]
    initial_lots = [row['quantity'] for row in orders]
    assert len(set(names)) == len(names) and all(q > 0 for q in initial_lots) and min(costs) >= 0
    uniform = [3 * q // 4 for q in initial_lots]
    budget = D(receipt['baseline_marked_budget_usd'])
    assert sum(q * mark for q, mark in zip(uniform, marks, strict=True)) == budget
    uniform_lots = {name: q for name, q in zip(names, uniform, strict=True) if q}
    uniform_hash = sha256(json.dumps(uniform_lots, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert uniform_hash == receipt['baseline_positive_lots_sha256']
    scenario = receipt['scenario']
    assert (scenario['horizon_sessions'], scenario['block_sessions'], scenario['chunk_paths']) == (252, 21, 256)
    design, starts = core.terminal_paths(law, {'seed': scenario['selection_seed'], 'paths': n_paths, 'blocks': 12})
    assert core.gate.ledger_hash(starts.tolist()) == receipt['archive_selection_digest']
    returns_after_cost = design - np.array([float(cost / mark) for cost, mark in zip(costs, marks, strict=True)])
    covariance = np.cov(law, rowvar=False, ddof=1)
    ordinary_fit = allocate(covariance, names, marks, initial_lots, uniform, compare_shrinkage=False)
    with_floor = allocate_with_floor(covariance, returns_after_cost, nav, names, marks, initial_lots, uniform)
    assert ordinary_fit['lot_caps'] == with_floor['lot_caps']
    actual = {
        'uniform': uniform, 'sample_covariance': ordinary_fit['sample_covariance']['lots'],
        'sample_covariance_with_growth_floor': with_floor['lots'],
    }
    packages = {}
    for name, lot_vector in actual.items():
        lots = [int(q) for q in lot_vector]
        assert all(q == raw and 0 <= q <= with_floor['lot_caps'][key]
                   for key, q, raw in zip(names, lots, lot_vector, strict=True))
        marked = sum(q * mark for q, mark in zip(lots, marks, strict=True))
        limit_notional = sum(q * limit for q, limit in zip(lots, limit_prices, strict=True))
        fee_usd = limit_notional * fee
        reserve = limit_notional + fee_usd
        assert 0 <= budget - marked <= D('0.001') * budget and reserve <= cash
        weights = np.array([float(q * mark / nav) for q, mark in zip(lots, marks, strict=True)])
        net = returns_after_cost @ weights
        assert (net > -1).all()
        packages[name] = {
            'lots': lots, 'positive_lots': {key: q for key, q in zip(names, lots, strict=True) if q},
            'marked_usd': str(marked), 'limit_notional_usd': str(limit_notional), 'fee_usd': str(fee_usd),
            'cash_reserved_usd': str(reserve), 'settled_cash_remaining_usd': str(cash - reserve),
            'design_mean_net_log': float(np.log1p(net).mean()),
        }
    constrained = packages['sample_covariance_with_growth_floor']
    rounded = with_floor['rounding']
    chosen = next(row for row in rounded['candidates'] if row['mix_fraction'] == rounded['selected_mix_fraction'])
    assert chosen['lots'] == constrained['lots'] and chosen['design_growth_gap'] >= 0
    assert constrained['design_mean_net_log'] >= packages['uniform']['design_mean_net_log'] - 1e-14
    return {
        'case': case, 'law': law, 'scenario': scenario, 'nav': nav, 'marks': marks, 'costs': costs, 'budget': budget,
        'packages': packages, 'growth_floor_optimization': {k: v for k, v in with_floor.items() if k != 'lots'},
    }


def evaluate_case(trial, protocol):
    scenario = trial['scenario']
    count, chunk = protocol['evaluation_paths'], scenario['chunk_paths']
    seed = scenario['evaluation_seed_native'] + protocol['evaluation_seed_offset']
    paths = np.concatenate([core.terminal_paths(trial['law'], {
        'seed': seed + index, 'paths': min(chunk, count - start), 'blocks': 12,
    })[0] for index, start in enumerate(range(0, count, chunk))])
    marks, costs, nav = trial['marks'], trial['costs'], trial['nav']
    packages = trial['packages']
    realized, normalized = {}, {}
    for name, package in packages.items():
        lots = package['lots']
        realized[name] = score(lots, marks, costs, nav, paths, .99, .10)
        scale = trial['budget'] / D(package['marked_usd'])
        normalized[name] = score([q * scale for q in lots], marks, costs, nav, paths, .99, .10)
    target = 'sample_covariance_with_growth_floor'
    controls = ('uniform', 'sample_covariance')
    comparisons = {name: {
        'integer_orders': paired_comparison(realized[name], realized[target]),
        'same_marked_budget': paired_comparison(normalized[name], normalized[target]),
    } for name in controls}
    counts = {name: value[0]['strict_exceedance_paths_certified'] for name, value in realized.items()}
    diagnostics = comparisons['uniform'].values()
    conditions = {
        'distinct_integer_orders': packages['uniform']['lots'] != packages[target]['lots'],
        'risk_gate_passed': counts[target] <= count // 100,
        'es99_improves': all(row['es99_reduction'] > 0 for row in diagnostics),
        'point_growth_nonnegative': all(row['mean_paired_net_log_delta'] >= 0 for row in diagnostics),
        'lower_mc95_growth_nonnegative': all(row['mc95_paired_net_log_interval'][0] >= 0 for row in diagnostics),
    }
    return {
        **trial['case'], 'evaluation_seed': seed, 'evaluation_paths': len(paths),
        'packages': {name: {k: v for k, v in package.items() if k != 'lots'} for name, package in packages.items()},
        'growth_floor_optimization': trial['growth_floor_optimization'],
        'metrics': {name: value[0] for name, value in realized.items()},
        'comparisons': comparisons, 'conditions': conditions, 'qualifies': all(conditions.values()),
    }


def run():
    protocol_path = HERE / 'protocol.json'
    assert digest(protocol_path) == PROTOCOL_SHA256
    protocol = json.loads(protocol_path.read_bytes())
    lock_path = HERE / 'input_checksums.json'
    assert digest(lock_path) == INPUT_CHECKSUMS_SHA256
    lock = json.loads(lock_path.read_bytes())
    frozen_trials = []
    for case in protocol['cases']:
        receipt, law = read_case(case, lock[case['id']])
        frozen_trials.append(select_packages(case, receipt, law, protocol['selection_paths']))
    outcomes = [evaluate_case(trial, protocol) for trial in frozen_trials]
    return {
        'protocol_sha256': PROTOCOL_SHA256, 'input_checksums_sha256': digest(lock_path),
        'cases': outcomes, 'transition_to_money_path_replay': all(case['qualifies'] for case in outcomes),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        data = run()
    body = (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False, default=str) + '\n').encode()
    if args.check:
        assert body == args.output.read_bytes()
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
