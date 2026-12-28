"""Exact sensitivity of paired tail metrics to regime-1 mass."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT.parents[3]))

from research.stages.s09.conditional_path_2020.forecast_tail_robustness import audit


def read_protocol():
    raw = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(raw)
    for relative, expected in protocol['input_sha256'].items():
        actual = sha256((ROOT / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f'Input digest differs: {relative}')
    return raw, protocol


def str_fraction(value):
    return str(value)


def law_for(w, regime_one_key, outside_key):
    return {key: mass for key, mass in ((regime_one_key, w), (outside_key, 1 - w)) if mass}


def scenario_result(name, scenario, family, variant, protocol, base_protocol, verified):
    control, candidate = [
        audit.verify_arm(scenario['arms'][forecast], forecast, family, variant, base_protocol, verified)
        for forecast in base_protocol['forecasts']
    ]
    regime_weights = {key: Fraction(value) for key, value in base_protocol['regime_weights'].items()}
    regime_one = '1'
    if regime_one not in regime_weights:
        raise ValueError('The protocol has no regime 1')
    regime_one_keys = [key for key in control if key[0] == regime_one]
    outside_keys = [key for key in control if key[0] != regime_one]
    if not regime_one_keys or not outside_keys:
        raise ValueError('Both regime 1 and outside leaves are required')

    separation = {}
    for forecast, losses in zip(base_protocol['forecasts'], (control, candidate), strict=True):
        min_regime_one = min(losses[key] for key in regime_one_keys)
        max_outside = max(losses[key] for key in outside_keys)
        if min_regime_one <= max_outside:
            raise ValueError(f'Regime 1 is not strictly worst for {forecast}')
        separation[forecast] = {
            'minimum_regime_1_loss_usd': str_fraction(min_regime_one),
            'maximum_outside_loss_usd': str_fraction(max_outside),
            'strict_gap_usd': str_fraction(min_regime_one - max_outside),
        }

    differences = {key: candidate[key] - control[key] for key in control}
    regime_one_witness = min(regime_one_keys, key=differences.__getitem__)
    outside_witness = min(outside_keys, key=differences.__getitem__)
    d1, d0 = differences[regime_one_witness], differences[outside_witness]
    alphas = [Fraction(value) for value in base_protocol['tail_masses']]
    if d1 == d0:
        raise ValueError('The ES difference is constant, so a unique root is undefined')
    root = -d0 / (d1 - d0)
    witnesses = {
        'regime_1': {'regime': regime_one_witness[0], 'access': regime_one_witness[1]},
        'outside': {'regime': outside_witness[0], 'access': outside_witness[1]},
    }

    legacy = audit.bounds(scenario['arms'], family, variant, base_protocol, verified)
    if Fraction(legacy['difference_bounds_usd'][0]) != d1:
        raise ValueError('w=4/9 lower bound does not reproduce forecast_tail_robustness')

    checks = {}
    for alpha in alphas:
        epsilon = min(alpha / 1000, (1 - alpha) / 1000)
        candidates = {
            'w_0': Fraction(0),
            'w_1': Fraction(1),
            'w_alpha': alpha,
            'w_alpha_below': alpha - epsilon,
            'w_alpha_above': alpha + epsilon,
            'w_reference_4_9': regime_weights[regime_one],
        }
        alpha_root = alpha * root
        if 0 <= alpha_root <= alpha:
            candidates['w_es_zero'] = alpha_root
        tail_cases = {}
        for label, w in candidates.items():
            law = law_for(w, regime_one_witness, outside_witness)
            actual_var, actual_es = audit.paired_tail_difference(control, candidate, law, alpha)
            expected_var = d1 if w > alpha else d0
            expected_es = d1 if w >= alpha else (w * d1 + (alpha - w) * d0) / alpha
            if (actual_var, actual_es) != (expected_var, expected_es):
                raise ValueError(f'Exact tail check failed at alpha={alpha}, w={w}, label={label}')
            tail_cases[label] = {
                'w': str_fraction(w),
                'law': {f'{key[0]}/{key[1]}': str_fraction(mass) for key, mass in law.items()},
                'paired_var_difference_usd': str_fraction(actual_var),
                'paired_es_difference_usd': str_fraction(actual_es),
            }
        threshold = alpha_root
        if d0 > 0 and d1 > 0:
            vaR_positive = 'all w in [0,1]'
        elif d0 > 0:
            vaR_positive = 'w <= alpha'
        elif d1 > 0:
            vaR_positive = 'w > alpha'
        else:
            vaR_positive = 'none'
        if d0 > 0 and d1 > 0:
            es_positive = 'all w in [0,1]'
        elif d0 <= 0 and d1 <= 0:
            es_positive = 'none'
        elif d0 <= 0 < d1 and 0 <= threshold <= alpha:
            es_positive = f'w > {threshold}'
        elif d0 > 0 >= d1 and 0 <= threshold <= alpha:
            es_positive = f'w < {threshold}'
        else:
            es_positive = 'none'
        tail_cases['strict_positivity'] = {
            'VaR': vaR_positive,
            'ES': es_positive,
            'VaR_boundary_w_equals_alpha_is_positive': d0 > 0,
            'ES_boundary_w_equals_alpha_is_positive': d1 > 0,
            'ES_zero_root_w': str_fraction(threshold) if 0 <= threshold <= alpha else None,
        }
        checks[str(1 - alpha)] = {
            'alpha': str_fraction(alpha),
            'd1_minimum_paired_difference_usd': str_fraction(d1),
            'd0_minimum_paired_difference_usd': str_fraction(d0),
            'd1_witness': witnesses['regime_1'],
            'd0_witness': witnesses['outside'],
            'checks': tail_cases,
        }

    return {
        'tail_regime': regime_one,
        'strict_loss_separation': separation,
        'paired_leaf_difference_minima_usd': {
            'regime_1_d1': str_fraction(d1),
            'outside_d0': str_fraction(d0),
        },
        'witnesses': witnesses,
        'reference_w_4_9_reproduces_accepted_lower_bound': True,
        'reference_bounds_usd': legacy['difference_bounds_usd'],
        'tail_masses': checks,
    }


def calculate():
    raw, protocol = read_protocol()
    base_protocol_raw = (audit.HERE / 'protocol.json').read_bytes()
    base_protocol = json.loads(base_protocol_raw)
    scenarios = audit.load_inputs(base_protocol)
    verified = set()
    results = {}
    for name, scenario in scenarios.items():
        family = 'series' if name == 'series_R26' else 'separated'
        variant = name.removeprefix('separated_')
        results[name] = scenario_result(name, scenario, family, variant, protocol, base_protocol, verified)
    return {
        'protocol_sha256': sha256(raw).hexdigest(),
        'accepted_audit_protocol_sha256': sha256(base_protocol_raw).hexdigest(),
        'verified_unique_books': len(verified),
        'mass_law': 'At each w, place w on the minimum-difference shared regime-1 leaf and 1-w on one minimum-difference shared leaf in a single outside regime.',
        'comparisons': results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    target = HERE / 'result.json'
    result = (json.dumps(calculate(), indent=2, ensure_ascii=False) + '\n').encode()
    if args.check:
        if target.read_bytes() != result:
            raise SystemExit('result.json differs')
        print('result.json: OK')
    else:
        target.write_bytes(result)
        print('result.json: written')


if __name__ == '__main__':
    main()
