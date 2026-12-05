"""Фиксированный бюджет двух групп и отдельная проверка трех масок удержания."""

from argparse import ArgumentParser
from dataclasses import dataclass
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from inspect import getfile
from io import BytesIO
from itertools import product
import json
from pathlib import Path

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_fill_stress import run as p7
from research.algorithm_growth.conditional_execution.holding_allocation_growth_floor import constrained as p2_solver
from tools.s08.risk import expected_shortfall
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '9ac788437f121ecbacf0f000777e51be7a507f32e0043bcd71061c599b2e859d'
GROUPS = ('small_capacity', 'large_capacity')
MASKS = (*GROUPS, 'all')
THRESHOLD = F(1, 10)


@dataclass(frozen=True)
class Source:
    names: list[str]
    marks: list[D]
    limits: list[D]
    costs: list[D]
    original: list[int]
    baseline: list[int]
    lot_caps: list[int]
    nav: D
    fee: D
    law: np.ndarray
    source_scenario: dict
    groups: dict[str, list[int]]
    budgets: dict[str, D]
    p1: dict
    p2: dict


def frozen_inputs(protocol):
    p1_path = HERE.parent / 'holding_allocation_transfer'
    p2_path = HERE.parent / 'holding_allocation_growth_floor'
    raw = json.loads(p7.checked(p1_path / 'input.json', protocol['input_sha256']))
    p1 = json.loads(p7.checked(p1_path / 'result.json', protocol['p1_result_sha256']))
    p2_body = json.loads(p7.checked(p2_path / 'result.json', protocol['p2_result_sha256']))
    p7.checked(Path(getfile(p2_solver)), protocol['p2_solver_sha256'])
    with np.load(BytesIO(p7.checked(p1_path / 'law.npz', protocol['law_sha256'])), allow_pickle=False) as archive:
        assert archive.files == ['block_returns']
        law = archive['block_returns']
    p2, = [row for row in p2_body['cases'] if row['id'] == protocol['case_id']]
    assert raw['signal'] == protocol['signal'] == p2['signal'] and raw['execution'] == protocol['execution']
    assert raw['law_sha256'] == p1['law_sha256'] == protocol['law_sha256']
    assert p1['input_sha256'] == protocol['input_sha256']
    scenario = raw['scenario']
    assert (scenario['horizon_sessions'], scenario['block_sessions'], scenario['chunk_paths']) == (252, 21, 256)
    names = [row['security_id'] for row in raw['orders']]
    marks = [D(row['mark_usd']) for row in raw['orders']]
    limits = [D(row['limit_usd']) for row in raw['orders']]
    original = [row['quantity'] for row in raw['orders']]
    nav = D(raw['capital_usd'])
    assert nav == D(raw['settled_cash_usd']) == D(protocol['nav_usd']) and raw['fee_bps'] == protocol['fee_bps']
    fee = D(raw['fee_bps']) / 10000
    costs = [limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)]
    assert len(set(names)) == len(names) == 236 and law.shape == (232, len(names))
    assert np.isfinite(law).all() and (law > -1).all() and min(marks) > 0 and min(costs) >= 0
    assert all(type(q) is int and q > 0 for q in original)
    baseline = [3 * q // 4 for q in original]
    positive = {key: q for key, q in zip(names, baseline, strict=True) if q}
    assert p7.canonical_hash(positive) == protocol['baseline_positive_lots_sha256'] == raw['baseline_positive_lots_sha256']
    assert positive == p2['packages']['uniform']['positive_lots']
    maximum = max(q * mark for q, mark in zip(baseline, marks, strict=True))
    assert maximum == D('248.13') and F(maximum) == F(p2['growth_floor_optimization']['maximum_name_marked_exposure'])
    lot_caps = [min(q, int(maximum // mark)) for q, mark in zip(original, marks, strict=True)]
    assert dict(zip(names, lot_caps, strict=True)) == p2['growth_floor_optimization']['lot_caps']
    ordering = sorted(range(len(names)), key=lambda i: (marks[i] * original[i], names[i]))
    midpoint = len(ordering) // 2
    groups = {GROUPS[0]: ordering[:midpoint], GROUPS[1]: ordering[midpoint:], 'all': list(range(len(names)))}
    budgets = {tag: sum((baseline[i] * marks[i] for i in columns), D(0)) for tag, columns in groups.items()}
    for tag in GROUPS:
        entry, columns = protocol['groups'][tag], groups[tag]
        assert len(columns) == entry['names'] and budgets[tag] == D(entry['marked_usd']) > 0
        assert p7.canonical_hash(sorted(names[i] for i in columns)) == entry['sorted_ids_sha256']
    assert budgets['all'] == D(raw['baseline_marked_budget_usd']) == D(p2['packages']['uniform']['marked_usd'])
    return Source(names, marks, limits, costs, original, baseline, lot_caps, nav, fee, law, scenario, groups, budgets, p1, p2)


def group_mixtures(data, tag, full_covariance, design_net):
    cols = data.groups[tag]
    covariance = full_covariance[np.ix_(cols, cols)]
    marks = [F(data.marks[i]) for i in cols]
    names = [data.names[i] for i in cols]
    baseline = [data.baseline[i] for i in cols]
    lot_caps = [data.lot_caps[i] for i in cols]
    target = F(data.budgets[tag])
    caps = np.array([float(min(1, q * mark / target)) for q, mark in zip(lot_caps, marks, strict=True)])
    initial = np.array([float(q * mark / target) for q, mark in zip(baseline, marks, strict=True)])
    scenarios = design_net[:, cols] * float(target / F(data.nav))
    increments = scenarios @ initial
    wealth = 1 + increments
    assert (wealth > 0).all()
    weights, continuous = p2_solver._continuous(covariance, initial, caps, marks, lot_caps, target, scenarios, wealth)
    _, _, rounded = p2_solver._round(weights, initial, covariance, scenarios, wealth, float(np.log1p(increments).mean()),
                                      names, marks, lot_caps, baseline, target)
    candidates = rounded['candidates']
    assert tuple(row['mix_fraction'] for row in candidates) == (1, .75, .5, .25, 0)
    assert candidates[-1]['lots'] == baseline and candidates[-1]['within_caps']
    return {'names': names, 'global_lot_caps': lot_caps, 'marked_budget_usd': str(data.budgets[tag]),
            'continuous': {**continuous, 'weights': weights.tolist()}, 'candidates': candidates}


def design_gaps(lots, data, designs):
    result = {}
    for tag in MASKS:
        columns, returns, wealth = designs[tag]
        change = np.array([float(F((lots[i] - data.baseline[i]) * data.marks[i]) / F(data.nav)) for i in columns])
        result[tag] = p2_solver._design_delta(change, returns, wealth)
    return result


def choose_pairs(data, fitted, covariance, design_net):
    designs = {}
    for tag, columns in data.groups.items():
        returns = design_net[:, columns]
        control_weights = np.array([float(data.baseline[i] * data.marks[i] / data.nav) for i in columns])
        wealth = 1 + returns @ control_weights
        assert np.isfinite(wealth).all() and (wealth > 0).all()
        designs[tag] = columns, returns, wealth

    combinations, feasible = [], []
    for pair in product(*(fitted[tag]['candidates'] for tag in GROUPS)):
        lots = [0] * len(data.names)
        for tag, row in zip(GROUPS, pair, strict=True):
            for index, q in zip(data.groups[tag], row['lots'], strict=True):
                lots[index] = q
        marked = {tag: sum((lots[i] * data.marks[i] for i in data.groups[tag]), D(0)) for tag in MASKS}
        cash = sum(q * limit * (1 + data.fee) for q, limit in zip(lots, data.limits, strict=True))
        caps_ok = all(0 <= q <= cap for q, cap in zip(lots, data.lot_caps, strict=True))
        gaps = design_gaps(lots, data, designs)
        weights = np.array([float(q * mark / data.budgets['all']) for q, mark in zip(lots, data.marks, strict=True)])
        variance = float(weights @ covariance @ weights)
        reasons = []
        for tag in GROUPS:
            if marked[tag] != data.budgets[tag]:
                reasons.append(f'{tag}:marked_budget')
        for tag in MASKS:
            if gaps[tag] is None or gaps[tag] < 0:
                reasons.append(f'{tag}:design_growth')
        if not caps_ok:
            reasons.append('global_lot_caps')
        if cash > data.nav:
            reasons.append('cash_reserve')
        mixes = {tag: row['mix_fraction'] for tag, row in zip(GROUPS, pair, strict=True)}
        receipt = {'mixes': mixes, 'marked_usd': {k: str(v) for k, v in marked.items()},
                   'marked_gap_usd': {k: str(data.budgets[k] - v) for k, v in marked.items()},
                   'design_mean_log_gaps': gaps, 'reserved_usd': str(cash), 'within_global_caps': caps_ok,
                   'variance': variance, 'strictly_admissible': not reasons, 'rejection_reasons': reasons,
                   'distinct_from_baseline': lots != data.baseline}
        combinations.append(receipt)
        if not reasons:
            feasible.append((receipt, lots))
    assert len(combinations) == 25 and any(lots == data.baseline for _, lots in feasible)
    distinct = {tuple(lots) for _, lots in feasible if lots != data.baseline}
    chosen, lots = min(feasible, key=lambda item: (item[0]['variance'], -item[0]['design_mean_log_gaps']['all'],
                                                   *(item[0]['mixes'][tag] for tag in GROUPS)))
    status = ('distinct_package' if lots != data.baseline else
              'baseline_minimum' if distinct else 'no_distinct_feasible_package')
    return lots, {'status': status, 'combinations': combinations, 'chosen': chosen,
                  'strictly_admissible_combinations': len(feasible), 'strictly_admissible_distinct_packages': len(distinct)}


def select(protocol, data):
    scenario = data.source_scenario
    paths, starts = core.terminal_paths(data.law, {'seed': scenario['selection_seed'], 'paths': protocol['design_paths'], 'blocks': 12})
    source_path = HERE.parent / 'holding_allocation_transfer/input.json'
    source = json.loads(p7.checked(source_path, protocol['input_sha256']))
    assert core.gate.ledger_hash(starts.tolist()) == source['archive_selection_digest']
    design_net = paths - np.array([float(cost / mark) for cost, mark in zip(data.costs, data.marks, strict=True)])
    covariance = np.cov(data.law, rowvar=False, ddof=1)
    try:
        groups = {tag: group_mixtures(data, tag, covariance, design_net) for tag in GROUPS}
    except (RuntimeError, ValueError) as error:
        return {'protocol_sha256': PROTOCOL_SHA256, 'status': 'blocked_p2_group_solver', 'reason': str(error)}
    lots, receipt = choose_pairs(data, groups, covariance, design_net)
    selected = {k: q for k, q in zip(data.names, lots, strict=True) if q}
    return {'protocol_sha256': PROTOCOL_SHA256, 'groups': groups, **receipt,
            'design_start_indices_sha256': source['archive_selection_digest'],
            'positive_lots': selected, 'positive_lots_sha256': p7.canonical_hash(selected)}


def fixed_path_metrics(paths, portfolio):
    gains = paths @ portfolio.exposure
    loss = -gains / (1 - portfolio.transition_total)
    full = 1 - portfolio.transition_total + gains
    assert np.isfinite(full).all() and (full > 0).all()
    strict = loss > float(THRESHOLD)
    borderline = abs(loss - float(THRESHOLD)) <= 1e-12
    if borderline.any():
        limit = THRESHOLD * (1 - sum(cost for _, cost in portfolio.exact_positions))
        for i in np.flatnonzero(borderline):
            numerator = -sum(mark * F.from_float(float(change)) for (mark, _), change in
                             zip(portfolio.exact_positions, paths[i], strict=True))
            strict[i] = numerator > limit
    return np.log(full), loss, int(strict.sum()), int(borderline.sum())


def excluded_draws(data, protocol):
    keys, seeds = p7.earlier_draws(data.source_scenario, data.p1, data.p2)
    p3 = json.loads(p7.checked(HERE.parent / 'holding_allocation_growth_precision/protocol.json', protocol['p3_protocol_sha256']))
    p7_plan = json.loads(p7.checked(HERE.parent / 'holding_allocation_fill_stress/protocol.json', protocol['p7_protocol_sha256']))
    for sample in (p3['sample'], p7_plan['fresh_sample']):
        previous_seeds = list(range(sample['first_seed'], sample['last_seed'] + 1))
        assert p7.canonical_hash(previous_seeds) == sample['seed_schedule_sha256']
        seeds.update(previous_seeds)
        for seed in previous_seeds:
            starts = np.random.default_rng(seed).integers(0, len(data.law), (sample['chunk_paths'], 12))
            keys.update(p7.row_keys(starts))
    return keys, seeds


def evaluate(protocol, data, selected):
    assert selected['status'] == 'distinct_package' and selected['chosen']['strictly_admissible']
    positive = selected['positive_lots']
    assert p7.canonical_hash(positive) == selected['positive_lots_sha256'] and positive.keys() <= set(data.names)
    lots = [positive.get(key, 0) for key in data.names]
    assert lots != data.baseline and all(type(q) is int and 0 <= q <= cap for q, cap in zip(lots, data.lot_caps, strict=True))
    sample = protocol['evaluation']
    chunk, count = sample['chunk_paths'], sample['paths']
    seeds = list(range(sample['first_seed'], sample['last_seed'] + 1))
    assert count == len(seeds) * chunk == 16384 and sample['blocks_per_path'] == 12
    assert p7.canonical_hash(seeds) == sample['seed_schedule_sha256']
    old_keys, old_seeds = excluded_draws(data, protocol)
    assert not set(seeds) & old_seeds

    reserves = [sum(q * limit * (1 + data.fee) for q, limit in zip(vector, data.limits, strict=True))
                for vector in (data.baseline, lots)]
    packages = {}
    for tag in MASKS:
        allowed = set(data.groups[tag])
        mask = [i in allowed for i in range(len(data.names))]
        packages[tag] = {side: p7.masked_package(vector, mask, data.marks, data.limits, data.costs,
                                                 data.fee, data.nav, reserve)
                         for side, vector, reserve in zip(('uniform', 'group_budget'), (data.baseline, lots), reserves, strict=True)}
        assert all(D(package.cash['marked_usd']) == data.budgets[tag] for package in packages[tag].values())
    risk = {(tag, side): {'logs': np.empty(count), 'losses': np.empty(count), 'strict': 0, 'borderline': 0}
            for tag in MASKS for side in packages[tag]}
    seen, digest = set(), sha256()
    for i, seed in enumerate(seeds):
        paths, starts = core.terminal_paths(data.law, {'seed': seed, 'paths': chunk, 'blocks': 12})
        keys = p7.row_keys(starts)
        if len(keys) != chunk or keys & (old_keys | seen):
            raise ValueError('Пересечение комбинаций блоков, оценка остановлена')
        seen.update(keys)
        digest.update(np.asarray(starts, dtype='<i8').tobytes())
        rows = slice(i * chunk, (i + 1) * chunk)
        for (tag, side), record in risk.items():
            package = packages[tag][side]
            logs, losses, strict, borderline = fixed_path_metrics(paths[:, package.columns], package.portfolio)
            record['logs'][rows], record['losses'][rows] = logs, losses
            record['strict'] += strict
            record['borderline'] += borderline

    results = {}
    for tag, pair in packages.items():
        sides = {side: {**package.cash, 'fixed_post_es99': expected_shortfall(risk[tag, side]['losses'], .99),
                        'mean_net_log': float(risk[tag, side]['logs'].mean()),
                        'strict_above_10pct': risk[tag, side]['strict'], 'borderline': risk[tag, side]['borderline']}
                 for side, package in pair.items()}
        paired = risk[tag, 'group_budget']['logs'] - risk[tag, 'uniform']['logs']
        mean = float(paired.mean())
        margin = float(t.ppf(.975, count - 1) * paired.std(ddof=1) / np.sqrt(count))
        es_delta = sides['uniform']['fixed_post_es99'] - sides['group_budget']['fixed_post_es99']
        conditions = {'lower_mc95_nonnegative': mean - margin >= 0, 'es99_nonincreasing': es_delta >= 0,
                      'strict_exceedance_probability_at_most_1pct': sides['group_budget']['strict_above_10pct'] * 100 <= count}
        results[tag] = {'packages': sides, 'paired_mean_net_log_delta': mean, 'mc95': [mean - margin, mean + margin],
                        'es99_reduction': es_delta, 'conditions': conditions, 'passes': all(conditions.values())}
    return {'paths': count, 'first_seed': seeds[0], 'last_seed': seeds[-1],
            'block_starts_le_i64_sha256': digest.hexdigest(), 'masks': results,
            'passes_all_masks': all(row['passes'] for row in results.values())}


def payload(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--select', action='store_true')
    mode.add_argument('--evaluate', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--selection-sha256')
    args = parser.parse_args()
    protocol = json.loads(p7.checked(HERE / 'protocol.json', PROTOCOL_SHA256))
    selection_path, result_path = HERE / 'selection.json', HERE / 'result.json'
    with threadpool_limits(limits=1, user_api='blas'):
        data = frozen_inputs(protocol)
        if args.select:
            body = payload(select(protocol, data))
            if selection_path.exists() and selection_path.read_bytes() != body:
                raise ValueError('Повтор выбора отличается от зафиксированного')
            selection_path.write_bytes(body)
        else:
            if not args.selection_sha256:
                parser.error('Для оценки нужен SHA256 заранее записанного выбора')
            locked = p7.checked(selection_path, args.selection_sha256)
            if args.check:
                assert payload(select(protocol, data)) == locked
            selection = json.loads(locked)
            assert selection['protocol_sha256'] == PROTOCOL_SHA256
            assessment = evaluate(protocol, data, selection) if selection['status'] == 'distinct_package' else None
            body = payload({'protocol_sha256': PROTOCOL_SHA256, 'selection_sha256': args.selection_sha256,
                            'selection_status': selection['status'], 'evaluation': assessment})
            if args.check:
                assert result_path.read_bytes() == body
            else:
                result_path.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
