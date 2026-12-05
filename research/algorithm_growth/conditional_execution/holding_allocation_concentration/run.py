"""Проверить postfill ES99 после точной дробной замены трех весов."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from math import comb, isclose
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from tools.s09 import growth_preflight_fills as fills
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
TRANSFER = HERE.parent / 'holding_allocation_transfer'
PROTOCOL_SHA256 = '8df5e3ce7a7e554f1a3ce8980de752fc2b2cf414d960f4b79c719185e37f0a41'
ES_TOLERANCE = 1e-12


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def first_swap(weights, relative_costs, caps_usd):
    maximum = max(weights.values())
    eligible = sorted(name for name, value in weights.items() if 0 < value < maximum)
    rejected = Counter()
    for triple in combinations(eligible, 3):
        w = [weights[name] for name in triple]
        c1, c2, c3 = (relative_costs[name] for name in triple)
        direction = (c2 - c3, c3 - c1, c1 - c2)
        norm_squared = sum(value ** 2 for value in direction)
        if not norm_squared:
            rejected['zero_direction'] += 1
            continue
        step = -2 * sum(value * d for value, d in zip(w, direction, strict=True)) / norm_squared
        if not step:
            rejected['zero_change'] += 1
            continue
        y = [value + step * d for value, d in zip(w, direction, strict=True)]
        if not all(0 < value < maximum for value in y):
            rejected['outside_positive_submaximum'] += 1
            continue
        if not all(value <= caps_usd[name] for name, value in zip(triple, y, strict=True)):
            rejected['cap'] += 1
            continue
        return eligible, rejected, dict(zip(triple, y, strict=True))
    return eligible, rejected, {}


def exact_receipt(weights, marks, limits, fee, cash, caps_usd, covered_names):
    assert all(0 <= value <= caps_usd[name] for name, value in weights.items())
    marked = sum(weights.values())
    squared = sum(value ** 2 for value in weights.values())
    largest = max(weights.values())
    limit_notional = sum(weights[name] * limits[name] / marks[name] for name in weights)
    fees = limit_notional * fee
    paid = limit_notional + fees
    assert paid <= cash
    positive = sorted(name for name, value in weights.items() if value > 0)
    covered = [name for name in positive if name in covered_names]
    assert covered == positive
    return {
        'marked_usd': str(marked),
        'sum_squared_marked_usd': str(squared),
        'hhi_risky_sleeve': str(squared / marked ** 2),
        'largest_marked_usd': str(largest),
        'max_weight_risky_sleeve': str(largest / marked),
        'max_weight_names': sorted(name for name, value in weights.items() if value == largest),
        'limit_notional_usd': str(limit_notional),
        'fee_usd': str(fees),
        'full_execution_cash_usd': str(paid),
        'full_execution_cost_vs_mark_usd': str(paid - marked),
        'unspent_settled_cash_usd': str(cash - paid),
        'positive_names': len(positive),
        'covered_positive_names': len(covered),
        'positive_names_sha256': core.gate.ledger_hash(positive),
    }, positive


def evaluate(before, after, marks, costs, nav, law, source, transfer_protocol, transfer_result):
    scenario = source['scenario']
    settings = {
        'sessions_per_year': scenario['horizon_sessions'],
        'block_sessions': scenario['block_sessions'],
        'selection_paths': transfer_protocol['selection_paths'],
        'evaluation_paths': transfer_protocol['evaluation_paths'],
    }
    seed = scenario['evaluation_seed_native'] + transfer_protocol['evaluation_seed_offset']
    _, paths, selection_hash = core.simulated_sets(
        law, {'evaluation_chunk_paths': scenario['chunk_paths']}, settings,
        {'selection_seed': scenario['selection_seed'], 'evaluation_seed': seed},
    )
    assert selection_hash == source['archive_selection_digest'] == transfer_result['archive_selection_digest']
    assert paths.shape == (4096, len(marks))
    assert len(paths) == transfer_result['evaluation_paths'] and seed == transfer_result['evaluation_seed']
    assert np.isfinite(paths).all()
    alpha, limit = transfer_protocol['confidence'], transfer_protocol['risk_limit']
    assert alpha == .99 and settings['sessions_per_year'] == 252
    mark_values, cost_values = list(marks.values()), list(costs.values())
    es = []
    for weights in (before, after):
        quantities = [weights[name] / mark for name, mark in marks.items()]
        metrics = fills.outcomes(paths, quantities, mark_values, cost_values, nav, alpha, limit)
        es.append(metrics['envelope_post']['es'])
    base_es = transfer_result['evaluation']['sample_covariance']['envelope_post']['es']
    assert isclose(es[0], base_es, rel_tol=0, abs_tol=ES_TOLERANCE)
    delta = es[1] - es[0]
    return {
        'evaluation_paths': len(paths),
        'evaluation_seed': seed,
        'evaluation_paths_sha256_f64_le': sha256(paths.astype('<f8', copy=False).tobytes()).hexdigest(),
        'postfill_es99_before': es[0],
        'postfill_es99_after': es[1],
        'postfill_es99_delta_after_minus_before': delta,
        'es99_differs': abs(delta) > ES_TOLERANCE,
    }


def run():
    protocol_path = HERE / 'protocol.json'
    assert digest(protocol_path) == PROTOCOL_SHA256
    assert (HERE / 'protocol.sha256').read_text().split() == [PROTOCOL_SHA256, 'protocol.json']
    protocol = json.loads(protocol_path.read_bytes())
    for name, expected in protocol['frozen_inputs_sha256'].items():
        assert digest(TRANSFER / name) == expected, f'Изменился вход {name}'
    source = json.loads((TRANSFER / 'input.json').read_bytes())
    transfer_protocol = json.loads((TRANSFER / 'protocol.json').read_bytes())
    result = json.loads((TRANSFER / 'result.json').read_bytes())
    assert source['signal'] == transfer_protocol['signal'] == '2017-03-31'
    assert result['concentration_control'] is None
    assert result['transfer_point_passes'] is False
    orders = source['orders']
    names = [order['security_id'] for order in orders]
    positions = result['portfolio_orders']['sample_covariance']
    base_lots = positions['lots']
    caps_lots = result['common_lot_caps']
    assert len(set(names)) == len(names) == len(orders) == len(caps_lots)
    assert set(names) == set(caps_lots) and base_lots.keys() <= caps_lots.keys()
    assert all(isinstance(q, int) and q > 0 for q in base_lots.values())
    marks = {name: Fraction(order['mark_usd']) for name, order in zip(names, orders, strict=True)}
    limits = {name: Fraction(order['limit_usd']) for name, order in zip(names, orders, strict=True)}
    fee = Fraction(source['fee_bps'], 10000)
    nav, cash = Fraction(source['capital_usd']), Fraction(source['settled_cash_usd'])
    costs = {name: limits[name] * (1 + fee) - marks[name] for name in names}
    relative_costs = {name: costs[name] / marks[name] for name in names}
    weights = {name: base_lots.get(name, 0) * marks[name] for name in names}
    caps_usd = {name: caps_lots[name] * marks[name] for name in names}
    with np.load(TRANSFER / 'law.npz', allow_pickle=False) as archive:
        law = archive['block_returns']
    assert law.shape == (source['evidence']['joint_block_count'], len(names))
    assert np.isfinite(law).all() and (law > -1).all()
    # Колонки law.npz сохранены prepare.py в порядке source['orders']
    covered_names = set(names)
    before, before_support = exact_receipt(weights, marks, limits, fee, cash, caps_usd, covered_names)
    assert Fraction(before['marked_usd']) == Fraction(positions['marked_usd'])
    assert Fraction(before['full_execution_cash_usd']) == Fraction(positions['required_usd'])
    eligible, rejected, replacement = first_swap(weights, relative_costs, caps_usd)
    receipt = {
        'protocol_sha256': PROTOCOL_SHA256,
        'input_sha256': protocol['frozen_inputs_sha256'],
        'signal': source['signal'],
        'law_columns': len(covered_names),
        'eligible_names': len(eligible),
        'eligible_triples': comb(len(eligible), 3),
        'examined_triples': sum(rejected.values()) + bool(replacement),
        'rejected_triples': dict(rejected),
        'before': before,
    }
    if not replacement:
        receipt['outcome'] = 'no_feasible_triple'
        return receipt
    swapped = weights | replacement
    after, after_support = exact_receipt(swapped, marks, limits, fee, cash, caps_usd, covered_names)
    assert before_support == after_support and before == after
    receipt.update({
        'outcome': 'feasible_triple',
        'first_triple': [{
            'security_id': name,
            'relative_cost': str(relative_costs[name]),
            'marked_usd_before': str(weights[name]),
            'marked_usd_after': str(value),
            'lots_before': str(weights[name] / marks[name]),
            'lots_after': str(value / marks[name]),
            'cap_marked_usd': str(caps_usd[name]),
        } for name, value in replacement.items()],
        'after': after,
        'risk': evaluate(weights, swapped, marks, costs, nav, law, source, transfer_protocol, result),
    })
    return receipt


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run()
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    output = HERE / 'result.json'
    if args.check:
        assert output.read_bytes() == body, 'Артефакт не совпал с воспроизведением'
    else:
        output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
