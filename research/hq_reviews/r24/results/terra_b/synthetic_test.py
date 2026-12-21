#!/usr/bin/env python3
"""Независимые искусственные проверки точных границ Terra B R24"""
from fractions import Fraction
from itertools import combinations_with_replacement
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
RATE = Fraction(3, 10000)
METRICS = ('p', 'f', 'total', 'fee_delta', 'price_fee', 'quantity_fee', 'total_delta')
RADII = ('0', '1', '10', '100', 'LIMIT')
MODES = ('FULL_CAP', 'FREE_CAP')


def require(value, message):
    if not value:
        raise AssertionError(message)


def reference_upper(C, L, d, radius):
    distance = d * (L - C)
    require(C > 0 and L > 0 and d in (-1, 1) and distance >= 0, 'bad fixture')
    return distance if radius == 'LIMIT' else min(distance, Fraction(int(radius), 10000) * C)


def reference(Q, C, d, levels):
    """Независимая арифметика без сжатого представления кандидата"""
    q = min(Q, len(levels))
    p = sum(levels[:q], Fraction(0))
    gross = q * C + d * p
    fee = RATE * gross
    archive = RATE * Q * C
    price_fee = RATE * d * p
    quantity_fee = -RATE * (Q - q) * C
    return {'q': q, 'p': p, 'g': gross, 'f': fee, 'total': p + fee,
            'fee_delta': fee - archive, 'price_fee': price_fee,
            'quantity_fee': quantity_fee, 'total_delta': p + fee - archive}


def unpack(scenario):
    require(isinstance(scenario, (tuple, list)) and len(scenario) == 3, 'scenario schema')
    K, zero_prefix, tail = scenario
    require(isinstance(K, int) and not isinstance(K, bool) and K >= 0, 'K')
    require(isinstance(zero_prefix, int) and not isinstance(zero_prefix, bool) and 0 <= zero_prefix <= K,
            'zero_prefix')
    tail = Fraction(tail)
    require(tail >= 0, 'negative tail')
    return K, zero_prefix, tail


def levels(scenario):
    K, zero_prefix, tail = unpack(scenario)
    return (Fraction(0),) * zero_prefix + (tail,) * (K - zero_prefix)


def check_evaluate(module, Q, C, d, scenario):
    K, zero_prefix, tail = unpack(scenario)
    expected = reference(Q, C, d, levels(scenario))
    actual = module['evaluate'](Q, C, d, K, zero_prefix, tail)
    for field in ('q', 'p', 'g', 'f', 'total', 'fee_delta', 'price_fee', 'quantity_fee', 'total_delta'):
        require(Fraction(actual[field]) == expected[field], 'evaluate ' + field)
    require(Fraction(actual['fee_delta']) == Fraction(actual['price_fee']) + Fraction(actual['quantity_fee']),
            'commission decomposition')
    return expected


def control_examples(module):
    C, tail = Fraction(100), Fraction(1, 10)
    for d, gross, fee, price_fee, delta in (
            (1, Fraction(2001, 10), Fraction(6003, 100000), Fraction(3, 100000), Fraction(-2997, 100000)),
            (-1, Fraction(1999, 10), Fraction(5997, 100000), Fraction(-3, 100000), Fraction(-3003, 100000))):
        larger = check_evaluate(module, 3, C, d, (2, 1, tail))
        smaller = check_evaluate(module, 1, C, d, (2, 1, tail))
        require(larger['q'] == 2 and larger['p'] == tail, 'Q=3 common prefix')
        require(larger['g'] == gross and larger['f'] == fee, 'gross and fee')
        require(larger['price_fee'] == price_fee and larger['quantity_fee'] == -Fraction(3, 100),
                'sign of price and unfilled fee')
        require(larger['fee_delta'] == delta and larger['total_delta'] == tail + delta, 'fee delta')
        require(smaller['q'] == 1 and smaller['p'] == 0 and smaller['g'] == C, 'Q=1 first price')
        zero = check_evaluate(module, 3, C, d, (0, 0, Fraction(0)))
        require(zero['q'] == zero['p'] == zero['f'] == 0 and zero['fee_delta'] == -Fraction(9, 100),
                'K=0 fee saving')
        equal1 = check_evaluate(module, 2, C, d, (2, 1, tail))
        equal2 = check_evaluate(module, 2, C, d, (2, 1, tail))
        require(equal1 == equal2, 'identical quantities see identical prefix')


def upper_examples(module):
    C = Fraction(100)
    for d in (-1, 1):
        for L in (C, C + d * Fraction(1, 2)):
            for radius in RADII:
                actual = Fraction(module['upper'](C, L, d, radius))
                require(actual == reference_upper(C, L, d, radius), 'upper bound')
        require(Fraction(module['upper'](C, C, d, 'LIMIT')) == 0, 'C=L')


def finite_cases(Q, N, U, mode):
    """Полный перебор неубывающих трехточечных рядов и всех K"""
    point_set = sorted({Fraction(0), U / 2, U})
    capacities = (N,) if mode == 'FULL_CAP' else range(N + 1)
    for K in capacities:
        yield from combinations_with_replacement(point_set, K)


def extreme_grid(module):
    total_cases = 0
    total_series = 0
    for C in (Fraction(100), Fraction(1001, 100)):
        for d in (-1, 1):
            for L in (C, C + d * Fraction(1, 2)):
                for radius in RADII:
                    U = reference_upper(C, L, d, radius)
                    for mode in MODES:
                        for N in range(5):
                            for Q in range(N + 1):
                                observed = [reference(Q, C, d, sequence) for sequence in finite_cases(Q, N, U, mode)]
                                result = module['single_bounds'](Q, N, C, L, d, radius, mode)
                                require(set(METRICS).issubset(result), 'all cost objectives')
                                for metric in METRICS:
                                    lo = min(item[metric] for item in observed)
                                    hi = max(item[metric] for item in observed)
                                    bound = result[metric]
                                    require(Fraction(bound['low']) == lo and Fraction(bound['high']) == hi,
                                            'exhaustive extrema ' + metric)
                                    candidate_k = (N,) if mode == 'FULL_CAP' else (0, Q)
                                    candidates = {(K, K, Fraction(0)) for K in candidate_k}
                                    candidates.update((K, 0, U) for K in candidate_k)
                                    for end, expected in (('low', lo), ('high', hi)):
                                        witness = bound[end + '_scenario']
                                        K, prefix, tail = unpack(witness)
                                        require(K <= N and (mode != 'FULL_CAP' or K == N), 'capacity witness')
                                        require(tail <= U, 'witness exceeds limit')
                                        actual = check_evaluate(module, Q, C, d, witness)
                                        require(actual[metric] == expected, 'witness attainment ' + metric)
                                        tied = [item for item in candidates
                                                if reference(Q, C, d, levels(item))[metric] == expected]
                                        require((K, prefix, tail) == min(tied), 'deterministic tie ' + metric)
                                total_cases += 1
                                total_series += len(observed)
    return {'cases': total_cases, 'admissible_discrete_series': total_series}


def incompatible_fee_extremes(module):
    Q, N, C, L, d = 3, 3, Fraction(100), Fraction(99), -1
    U = reference_upper(C, L, d, 'LIMIT')
    result = module['single_bounds'](Q, N, C, L, d, 'LIMIT', 'FULL_CAP')
    p_hi = Fraction(result['p']['high'])
    fee_hi = Fraction(result['f']['high'])
    total_hi = Fraction(result['total']['high'])
    require(p_hi == Q * U and fee_hi == RATE * Q * C, 'SELL separate maxima')
    require(total_hi == Q * U + RATE * Q * (C - U), 'SELL compatible maximum')
    require(total_hi < p_hi + fee_hi, 'incompatible maxima cannot be added')


def different_nav(module):
    actual = module['independent_bounds'](Fraction(1100), Fraction(1000), Fraction(0), Fraction(2),
                                          Fraction(2000), Fraction(2000), Fraction(0), Fraction(4))
    require(len(actual) == 2 and tuple(map(Fraction, actual)) == (Fraction(980), Fraction(1020)),
            'separate signal NAV denominators')


def independent_vs_shared(module):
    C, U, N = Fraction(100), Fraction(1, 10), 3
    small = module['single_bounds'](1, N, C, C + U, 1, 'LIMIT', 'FULL_CAP')['total']
    large = module['single_bounds'](3, N, C, C + U, 1, 'LIMIT', 'FULL_CAP')['total']
    lo, hi = module['independent_bounds'](Fraction(1000), Fraction(1000), Fraction(small['low']),
                                          Fraction(small['high']), Fraction(1000), Fraction(1000),
                                          Fraction(large['low']), Fraction(large['high']))
    independent_low, independent_high = Fraction(lo), Fraction(hi)
    require(independent_low == -Fraction(4003, 10000) and independent_high > 0,
            'independent interval')
    shared = []
    for row in combinations_with_replacement((Fraction(0), U / 2, U), N):
        a = reference(1, C, 1, row)['total']
        b = reference(3, C, 1, row)['total']
        shared.append(10000 * ((Fraction(1000) - a) / 1000 - (Fraction(1000) - b) / 1000))
    require(min(shared) == Fraction(3, 5) and independent_low < 0 < min(shared),
            'shared price row excludes independent negative edge')


def invalid_rows(module):
    module['validate_row']([], Fraction(0))
    module['validate_row']([Fraction(0), Fraction(0)], Fraction(0))
    module['validate_row']([Fraction(0), Fraction(1, 10)], Fraction(1, 10))
    for call, args in (
            (module['evaluate'], (3, Fraction(100), 1, 2, 3, Fraction(1, 10))),
            (module['evaluate'], (3, Fraction(100), 1, 2, -1, Fraction(1, 10))),
            (module['evaluate'], (3, Fraction(100), 1, 2, 1, Fraction(-1, 10))),
            (module['upper'], (Fraction(100), Fraction(99), 1, 'LIMIT')),
            (module['upper'], (Fraction(100), Fraction(101), -1, 'LIMIT')),
            (module['upper'], (Fraction(0), Fraction(1), 1, 'LIMIT')),
            (module['validate_row'], ([Fraction(0), Fraction(1, 10), Fraction(0)], Fraction(1, 10))),
            (module['validate_row'], ([Fraction(0), Fraction(-1, 10)], Fraction(1, 10))),
            (module['validate_row'], ([Fraction(0), Fraction(2, 10)], Fraction(1, 10)))):
        try:
            call(*args)
        except Exception:
            continue
        raise AssertionError('invalid row accepted')


def main():
    module = runpy.run_path(str(HERE / 'run.py'))
    checks = {}
    for name, function in (('artificial_buy_sell_prefix', control_examples),
                           ('upper_limit_and_zero_radius', upper_examples),
                           ('sell_incompatible_maxima', incompatible_fee_extremes),
                           ('different_signal_nav', different_nav),
                           ('independent_versus_shared', independent_vs_shared),
                           ('invalid_rows_are_rejected', invalid_rows)):
        try:
            function(module)
            checks[name] = {'status': 'PASS'}
        except Exception as error:
            checks[name] = {'status': 'FAIL', 'reason': type(error).__name__ + ': ' + str(error)}
    try:
        checks['exhaustive_small_nondecreasing_rows'] = {'status': 'PASS', **extreme_grid(module)}
    except Exception as error:
        checks['exhaustive_small_nondecreasing_rows'] = {'status': 'FAIL', 'reason': type(error).__name__ + ': ' + str(error)}
    status = 'PASS' if all(value['status'] == 'PASS' for value in checks.values()) else 'FAIL'
    print(json.dumps({'status': status, 'synthetic_only': True, 'checks': checks}, ensure_ascii=False, sort_keys=True))
    return 0 if status == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
