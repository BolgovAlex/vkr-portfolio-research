"""Восстановить отмеченный бюджет при округлении допускаемой покупки П4."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import run as prefix
from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import _whole_lots


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '1f8896c1e071a3ef8ee1a6a234fc2498e8428d2ffbc2821e520d171d013ef649'


def checked_json(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Контрольная сумма отличается: {path}')
    return json.loads(data)


def cents(value):
    amount = value * 100
    if amount.denominator != 1:
        raise ValueError(f'Сумма должна содержать целое число центов: {value}')
    return int(amount)


def usd(value):
    return str((D(value.numerator) / D(value.denominator)).quantize(D('.01')))


def subset_reference(shares, marks, target, names):
    """Независимо перебрать достижимые суммы и старшинство подмножеств в центах."""
    floor = [q // 1 for q in shares]
    remainders = [q - down for q, down in zip(shares, floor, strict=True)]
    spent = sum(q * mark for q, mark in zip(floor, marks, strict=True))
    room = cents(target - spent)
    eligible = sorted((i for i, r in enumerate(remainders) if r), key=lambda i: (-remainders[i], names[i]))
    reachable = {0: 0}
    for index, i in enumerate(eligible):
        flag = 1 << (len(eligible) - index - 1)
        cost = cents(marks[i])
        present = {amount + cost: rank | flag for amount, rank in reachable.items() if amount + cost <= room}
        for amount, rank in present.items():
            if rank > reachable.get(amount, -1):
                reachable[amount] = rank
    best = max(reachable)
    rank = reachable[best]
    chosen = floor.copy()
    for index, i in enumerate(eligible):
        chosen[i] += (rank >> (len(eligible) - index - 1)) & 1
    return chosen, spent + Fraction(best, 100), len(reachable)


def round_budget(names, marks, original, fraction, target):
    shares = [q * fraction for q in original]
    floor = [q // 1 for q in shares]
    floor_spent = sum(q * mark for q, mark in zip(floor, marks, strict=True))
    assert floor_spent <= target
    lots, spent = _whole_lots(shares, marks, target, names)
    reference_lots, reference_spent, reachable = subset_reference(shares, marks, target, names)
    assert lots == reference_lots and spent == reference_spent
    assert all(q in (down, down + int(ideal != down)) and q <= native
               for q, down, ideal, native in zip(lots, floor, shares, original, strict=True))
    assert spent == sum(q * mark for q, mark in zip(lots, marks, strict=True)) <= target
    return floor, floor_spent, lots, spent, reachable


def risk_result(rows, profile, config, independent):
    gate = prefix.GATE
    limits = {
        'expected_shortfall': profile['annual_loss_limit'],
        'tail_drawdown_constraint_value': profile['drawdown_limit'],
        'annualized_volatility': profile['annual_volatility_limit'],
        'risky_weight': config['max_equity_fraction'], 'largest_weight': config['max_name_fraction'],
    }
    if independent:
        limits['var_upper_95'] = profile['annual_loss_limit']
    failures = {}
    for mask, row in rows.items():
        if mask == 'no_fills':
            continue
        if 'missing_held_history' in row:
            failures[mask] = {'missing_held_history': row['missing_held_history']}
        else:
            exceeded = {key: {'actual': row[key], 'limit': limit} for key, limit in limits.items()
                        if row[key] > limit + gate.EPS}
            if exceeded:
                failures[mask] = exceeded
    passed = gate.all_admissible(rows, profile, config, independent)
    assert passed == (not failures)
    return {'passed': passed, 'limits': limits, 'comparison_tolerance': gate.EPS,
            'mask_results': rows, 'failed_masks': failures}


def run():
    protocol = checked_json(HERE / 'protocol.json', PROTOCOL_SHA256)
    source = checked_json(prefix.HERE / 'result.json', protocol['source_result_sha256'])
    p4 = checked_json(prefix.HERE / 'protocol.json', prefix.PROTOCOL_SHA256)
    assert source['status'] == 'complete' and source['protocol_sha256'] == prefix.PROTOCOL_SHA256
    assert source['source']['execution_pairs'][protocol['signal']] == protocol['execution']
    assert protocol['signal'] == str(prefix.FIRST)
    first = source['first_admission']
    assert first['status'] == 'admitted' and first['native']['status'] == prefix.PASS
    assert first['native']['signal_positions'] == {}
    nav = D(first['native']['signal_nav_usd'])
    cash = D(first['native']['settled_cash_on_signal_usd'])
    assert nav == cash == D(p4['starting_nav_usd'])
    fee = D(p4['fee_bps']) / 10000

    order_source = first['names']
    names = [row['security_id'] for row in order_source]
    original = [row['native_lots'] for row in order_source]
    marks = [Fraction(row['signal_mark_usd']) for row in order_source]
    limits = [D(row['limit_usd']) for row in order_source]
    assert len(set(names)) == len(names) == 63 and original.count(1) == 45
    assert all(type(q) is int and q > 0 for q in original)
    assert all(cents(mark) > 0 for mark in marks)
    assert first['native_orders'] == [[key, str(q), str(limit)]
                                      for key, q, limit in zip(names, original, limits, strict=True)]
    native_spent = sum(q * mark for q, mark in zip(original, marks, strict=True))
    assert native_spent == Fraction(first['native_marked_usd']) == Fraction('2433.39')
    fraction = Fraction(protocol['fraction'])
    target = Fraction((native_spent * fraction * 100) // 1, 100)
    assert target == Fraction(protocol['budget_usd'])
    floor, floor_spent, lots, spent, reachable = round_budget(names, marks, original, fraction, target)
    assert floor_spent == Fraction(first['marked_budget_usd']) == Fraction('435.59')
    assert {key: q for key, q in zip(names, floor, strict=True) if q} == {
        key: int(D(q)) for key, q, _ in first['packages']['uniform']['orders']}
    batch = [(key, D(q), limit) for key, q, limit in zip(names, lots, limits, strict=True) if q]
    reserve = sum(q * limit * (1 + fee) for _, q, limit in batch)
    assert 0 < len(batch) and 0 <= reserve <= cash and target >= spent

    rounding = {
        'native_marked_usd': usd(native_spent), 'target_usd': usd(target),
        'floor_marked_usd': usd(floor_spent), 'floor_gap_usd': usd(target - floor_spent),
        'restored_marked_usd': usd(spent), 'restored_gap_usd': usd(target - spent),
        'recovered_marked_usd': usd(spent - floor_spent), 'native_order_count': len(names),
        'floor_order_count': sum(q > 0 for q in floor), 'restored_order_count': len(batch),
        'one_more_lot_names': sum(q > down for q, down in zip(lots, floor, strict=True)),
        'native_cap_binding_names': [key for key, q, native in zip(names, lots, original, strict=True) if q == native],
        'independent_reachable_increment_amounts': reachable, 'independent_exact_solution_matches': True,
        'orders': [{'security_id': key, 'native_lots': maximum, 'ideal_lots': str(maximum * fraction),
                    'floor_lots': down, 'budget_lots': q, 'signal_mark_usd': usd(mark), 'limit_usd': str(limit)}
                   for key, maximum, down, q, mark, limit in zip(names, original, floor, lots, marks, limits, strict=True)],
    }
    gate = prefix.GATE
    retries = []
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        tape, settings, windows, rights, config, rule, _, profile, selection_seed, evaluation_seed, evidence = prefix.inputs(p4)
        assert evidence == source['source']
        first_day = prefix.FIRST
        prices = {key: D(str(price)) for key, price in
                  tape[2][first_day].set_index('security_id').close_nominal_candidate_usd.items()}
        assert all(Fraction(prices[key]) == mark for key, mark in zip(names, marks, strict=True))
        names_in_law, history, law, covariance, _, factors, selection_hash = prefix.annual.year.retry_certified_design(
            windows[first_day], rule, config, selection_seed[first_day], retries,
        )
        scenario = {
            'roster_count': len(names_in_law), 'selection_sha256': selection_hash,
            'selection_seed': selection_seed[first_day], 'evaluation_seed': evaluation_seed[first_day],
            'law_sha256': sha256(law.astype('<f8', copy=False).tobytes()).hexdigest(),
        }
        assert scenario == source['scenarios'][protocol['signal']]
        assert set(names) <= set(names_in_law)
        assert fee == D(str(settings['commission_bps_per_side'])) / 10000
        band = D(settings['limit_band'])
        rate = {key: (q + D('0.5')) * prices[key] / nav for key, q, _ in batch}
        with rights.adapt(), patch.object(gate, 'independent_assess', prefix.DEVELOPMENT.active_independent_assess):
            assert gate.replay.nominal_orders(rate, prices, {}, nav, cash, fee, band) == batch
            assert gate.replay.independent_orders(rate, prices, {}, nav, cash, fee, band) == tuple(batch)
            states = gate.projected({}, prices, nav, cash, batch, fee)
            designed = gate.assess(factors, names_in_law, covariance, states, profile)
            independent = gate.independent_assess(names_in_law, history, law, covariance, states, profile,
                                                  config, evaluation_seed[first_day])
        design_report = risk_result(designed, profile, config, independent=False)
        independent_report = risk_result(independent, profile, config, independent=True)

    return {
        'status': 'admitted' if design_report['passed'] and independent_report['passed'] else 'blocked_risk_admission',
        'protocol_sha256': PROTOCOL_SHA256, 'source_result_sha256': protocol['source_result_sha256'],
        'signal': protocol['signal'], 'execution': protocol['execution'], 'rounding': rounding,
        'money': {'starting_nav_usd': str(nav), 'settled_cash_usd': str(cash), 'reserved_usd': str(reserve),
                  'projected_settled_cash_usd': str(cash - reserve), 'fee_bps': p4['fee_bps'],
                  'two_native_order_generators_match': True},
        'scenario': scenario, 'solver_retries': retries,
        'risk': {'profile': p4['risk_profile'], 'design': design_report, 'independent': independent_report},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = HERE / 'result.json'
    payload = (json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        assert path.read_bytes() == payload
    else:
        path.write_bytes(payload)
    print(sha256(payload).hexdigest())


if __name__ == '__main__':
    main()
