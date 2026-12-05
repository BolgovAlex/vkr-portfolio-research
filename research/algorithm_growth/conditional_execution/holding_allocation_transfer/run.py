"""Сравнить принятый равномерный пакет и обычную ковариацию на втором сигнале."""

from argparse import ArgumentParser
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import allocate
from research.algorithm_growth.conditional_execution.holding_allocation_comparison.run import portfolio_metrics
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '789e6757958acc667c4211ba06c94eeb354177825ebbc1f6bd22864904de77b1'
INPUT_SHA256 = 'e4af7d705ea66d44138835bb065bac7d15dafff8c38ebac8577140f521ff0ca0'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def score(lots, marks, costs, nav, paths, alpha, limit):
    report, logs = portfolio_metrics(lots, marks, costs, nav, paths, alpha, limit)
    weights = np.array([float(q * m / nav) for q, m in zip(lots, marks, strict=True)])
    transition_costs = np.array([float(q * c / nav) for q, c in zip(lots, costs, strict=True)])
    assert (transition_costs >= 0).all() and transition_costs.sum() < 1
    residual = np.maximum(-paths * weights + limit * transition_costs, 0).sum(axis=1) - limit
    borderline = abs(residual) <= 1e-12
    count = int(((residual > 0) & ~borderline).sum())
    if borderline.any():
        threshold = Fraction(str(limit))
        exact = [(Fraction(q) * Fraction(m), threshold * Fraction(q) * Fraction(c))
                 for q, m, c in zip(lots, marks, costs, strict=True)]
        for path in paths[borderline]:
            crossing = sum(max(0, inc - value * Fraction.from_float(float(change)))
                           for (value, inc), change in zip(exact, path, strict=True))
            count += crossing > threshold * Fraction(nav)
    else:
        assert count == report['envelope_post']['paths_strictly_above_budget']
    report['borderline_paths'] = int(borderline.sum())
    report['strict_exceedance_paths_certified'] = count
    report['expected_net_return_full_execution'] = float(np.expm1(logs).mean())
    return report, logs


def paired_comparison(reference, comparison):
    ref_metrics, ref_logs = reference
    candidate_metrics, candidate_logs = comparison
    paired = candidate_logs - ref_logs
    average = float(paired.mean())
    margin = float(t.ppf(.975, len(paired) - 1) * paired.std(ddof=1) / np.sqrt(len(paired)))
    return {
        'es99_reduction': ref_metrics['envelope_post']['es'] - candidate_metrics['envelope_post']['es'],
        'mean_paired_net_log_delta': average,
        'mc95_paired_net_log_interval': [average - margin, average + margin],
    }


def matched_hhi(lots, names, marks, costs, caps, nav, paths, alpha, limit, reference):
    positions = [qty * Fraction(mark) for qty, mark in zip(lots, marks, strict=True)]
    ratios = [Fraction(cost) / Fraction(mark) for cost, mark in zip(costs, marks, strict=True)]
    for (left, right) in combinations(sorted(range(len(names)), key=names.__getitem__), 2):
        first, second = positions[left], positions[right]
        if ratios[left] != ratios[right] or first == second or min(first, second) <= 0:
            continue
        if second > caps[names[left]] * Fraction(marks[left]) or first > caps[names[right]] * Fraction(marks[right]):
            continue
        swapped = list(positions)
        swapped[left], swapped[right] = second, first
        exact_lots = [value / Fraction(mark) for value, mark in zip(swapped, marks, strict=True)]
        assert sorted(swapped) == sorted(positions)
        assert sum(p * c for p, c in zip(swapped, ratios, strict=True)) == sum(
            p * c for p, c in zip(positions, ratios, strict=True)
        )
        evaluated = score([D(q.numerator) / D(q.denominator) for q in exact_lots],
                          marks, costs, nav, paths, alpha, limit)
        return {
            'names': [names[left], names[right]],
            'original_marked_usd': [str(first), str(second)],
            'cost_to_mark': str(ratios[left]),
            'swapped_lots': [str(exact_lots[left]), str(exact_lots[right])],
            'exact_matching': {'marked_budget': True, 'hhi': True, 'transition_cost': True},
            'metrics': evaluated[0],
            'swapped_against_optimized': paired_comparison(reference, evaluated),
        }
    return None


def run(input_path, law_path):
    protocol_path = HERE / 'protocol.json'
    assert digest(protocol_path) == PROTOCOL_SHA256
    assert digest(input_path) == INPUT_SHA256
    protocol = json.loads(protocol_path.read_bytes())
    source = json.loads(input_path.read_bytes())
    assert source['signal'] == protocol['signal'] and source['execution'] == protocol['execution']
    assert source['archive_sha256'] == protocol['source_archive_sha256']
    assert source['law_sha256'] == digest(law_path)
    assert D(source['capital_usd']) == D(source['settled_cash_usd']) == 100000
    assert source['fee_bps'] == 3
    orders = source['orders']
    names = [order['security_id'] for order in orders]
    original = [order['quantity'] for order in orders]
    assert len(set(names)) == len(names) == 236 and all(q > 0 for q in original)
    marks = [D(order['mark_usd']) for order in orders]
    limits = [D(order['limit_usd']) for order in orders]
    fee = D(source['fee_bps']) / 10000
    nav, cash = D(source['capital_usd']), D(source['settled_cash_usd'])
    costs = [limit_price * (1 + fee) - mark for limit_price, mark in zip(limits, marks, strict=True)]
    original_control = [int(D(q) * D(protocol['control_fraction'])) for q in original]
    target = D(protocol['marked_budget_usd'])
    assert sum(q * mark for q, mark in zip(original_control, marks, strict=True)) == target
    baseline_lots = {key: q for key, q in zip(names, original_control, strict=True) if q}
    baseline_hash = sha256(json.dumps(baseline_lots, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert baseline_hash == source['baseline_positive_lots_sha256']
    with np.load(law_path, allow_pickle=False) as archive:
        assert archive.files == ['block_returns']
        law = archive['block_returns']
    assert law.shape == (232, len(names)) and np.isfinite(law).all() and (law > -1).all()
    covariance = np.cov(law, rowvar=False, ddof=1)
    fit = allocate(covariance, names, marks, original, original_control, compare_shrinkage=False)
    packages = {'uniform': original_control, 'sample_covariance': fit['sample_covariance']['lots']}
    portfolio_receipt = {}
    for tag, lots in packages.items():
        exact = sum(q * m for q, m in zip(lots, marks, strict=True))
        notional_limit = sum(q * l for q, l in zip(lots, limits, strict=True))
        pay = notional_limit * (1 + fee)
        assert all(0 <= q <= fit['lot_caps'][key] for key, q in zip(names, lots, strict=True))
        assert 0 <= target - exact <= target * D(protocol['maximum_relative_marked_gap']) and pay <= cash
        portfolio_receipt[tag] = {
            'marked_usd': str(exact), 'limit_notional_usd': str(notional_limit), 'fee_usd': str(notional_limit * fee),
            'required_usd': str(pay), 'unspent_settled_cash_usd': str(cash - pay),
            'lots': {key: q for key, q in zip(names, lots, strict=True) if q},
        }
    scenario = source['scenario']
    settings = {
        'sessions_per_year': scenario['horizon_sessions'], 'block_sessions': scenario['block_sessions'],
        'selection_paths': protocol['selection_paths'], 'evaluation_paths': protocol['evaluation_paths'],
    }
    fresh_seed = scenario['evaluation_seed_native'] + protocol['evaluation_seed_offset']
    _, paths, selection_hash = core.simulated_sets(law, {'evaluation_chunk_paths': scenario['chunk_paths']}, settings,
                                                  {'selection_seed': scenario['selection_seed'], 'evaluation_seed': fresh_seed})
    assert selection_hash == source['archive_selection_digest']
    alpha, limit = protocol['confidence'], protocol['risk_limit']
    native = {name: score(lots, marks, costs, nav, paths, alpha, limit) for name, lots in packages.items()}

    def normalized_comparison(exposure):
        scores = {}
        for name, lots in packages.items():
            scale = exposure / D(portfolio_receipt[name]['marked_usd'])
            scores[name] = score([q * scale for q in lots], marks, costs, nav, paths, alpha, limit)
        return paired_comparison(scores['uniform'], scores['sample_covariance'])

    control, candidate = native['uniform'], native['sample_covariance']
    contrasts = {
        'integer_orders': paired_comparison(control, candidate),
        'same_marked_budget': normalized_comparison(target),
        'marked_fraction_as_2019': normalized_comparison(nav * D(protocol['comparison_exposure_nav_fraction'])),
    }
    risk_counts = candidate[0]['strict_exceedance_paths_certified']
    gate = {
        'distinct_orders': packages['uniform'] != packages['sample_covariance'],
        'risk_gate_passed': risk_counts <= len(paths) // 100,
        'es99_reduction_all_comparisons': all(v['es99_reduction'] > 0 for v in contrasts.values()),
        'point_growth_nonnegative': all(v['mean_paired_net_log_delta'] >= 0 for v in contrasts.values()),
        'lower_mc95_growth_nonnegative': all(v['mc95_paired_net_log_interval'][0] >= 0 for v in contrasts.values()),
    }
    return {
        'protocol_sha256': PROTOCOL_SHA256, 'input_sha256': digest(input_path), 'law_sha256': source['law_sha256'],
        'evaluation_seed': fresh_seed, 'evaluation_paths': len(paths), 'archive_selection_digest': selection_hash,
        'portfolio_orders': portfolio_receipt, 'common_lot_caps': fit['lot_caps'],
        'optimization': {key: value for key, value in fit['sample_covariance'].items() if key != 'lots'},
        'evaluation': {name: value[0] for name, value in native.items()},
        'paired_comparisons': contrasts,
        'concentration_control': matched_hhi(packages['sample_covariance'], names, marks, costs, fit['lot_caps'],
                                            nav, paths, alpha, limit, candidate),
        'transfer_conditions': gate,
        'transfer_point_passes': all(value for key, value in gate.items() if key != 'lower_mc95_growth_nonnegative'),
        'transfer_with_mc95_passes': all(gate.values()),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=HERE / 'input.json')
    parser.add_argument('--law', type=Path, default=HERE / 'law.npz')
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run(args.input, args.law)
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        assert args.output.read_bytes() == body, 'Артефакт не совпал с воспроизведением'
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
