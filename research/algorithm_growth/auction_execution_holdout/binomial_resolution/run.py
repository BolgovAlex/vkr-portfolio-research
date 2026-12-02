"""Exact one-sided binomial sample-size and upper-limit calculations."""

import argparse
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from hashlib import sha256
from math import comb
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def probability_le_k(n, p, k):
    if n == 0 or k >= n:
        return Fraction(1)
    q = 1 - p
    return sum((Fraction(comb(n, i)) * p**i * q**(n - i) for i in range(k + 1)), Fraction(0))


def minimum_n(p, alpha, k):
    low, high = 0, 1
    while probability_le_k(high, p, k) > alpha:
        low, high = high, high * 2
    while high - low > 1:
        middle = (low + high) // 2
        if probability_le_k(middle, p, k) <= alpha:
            high = middle
        else:
            low = middle
    at_n = probability_le_k(high, p, k)
    at_previous = probability_le_k(high - 1, p, k)
    if at_n > alpha or at_previous <= alpha:
        raise ArithmeticError('Sample-size threshold is not minimal')
    return {
        'n': high,
        'cdf_at_n_exact': str(at_n),
        'cdf_at_n_minus_1_exact': str(at_previous),
        'n_passes': at_n <= alpha,
        'n_minus_1_fails': at_previous > alpha,
    }


def decimal_cdf(n, p, k):
    if k >= n:
        return Decimal(1)
    q = 1 - p
    return sum((Decimal(comb(n, i)) * p**i * q**(n - i) for i in range(k + 1)), Decimal(0))


def upper_limit(n, k, alpha):
    if k >= n:
        return {
            'defining_equation': 'uninformative: k >= n, upper limit = 1',
            'probability': '1',
            'percent_2dp': '100.00%',
        }
    with localcontext() as ctx:
        ctx.prec = 70
        target = Decimal(alpha.numerator) / Decimal(alpha.denominator)
        low, high = Decimal(0), Decimal(1)
        for _ in range(240):
            middle = (low + high) / 2
            if decimal_cdf(n, middle, k) > target:
                low = middle
            else:
                high = middle
        value = (low + high) / 2
        percent = (value * 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        definition = f'P_p(X <= {k}) = {alpha}; X ~ Binomial({n}, p)'
        return {
            'defining_equation': definition,
            'probability': format(value, '.30f'),
            'percent_2dp': f'{percent:.2f}%',
        }


def load_project_context(protocol):
    sources = {}
    for relative, expected in protocol['input_sha256'].items():
        raw = (ROOT / relative).read_bytes()
        actual = sha256(raw).hexdigest()
        if actual != expected:
            raise ValueError(f'Input digest differs: {relative}')
        sources[relative] = raw
    coverage = json.loads(sources['research/algorithm_growth/round6/coverage/result.json'])
    holdout = json.loads(sources['research/algorithm_growth/auction_execution_holdout/protocol.json'])
    return {
        'verified_input_sha256': {name: sha256(raw).hexdigest() for name, raw in sources.items()},
        'm05_full_supported_windows': coverage['counts_by_layers']['continuity_and_cash']['conservative_inventory_support_complete'],
        'm05_monthly_starts': coverage['origin_windows'],
        'm05_max_non_overlapping_return_windows': len(coverage['maximum_disjoint_return_windows']),
        'm05_non_overlapping_windows': coverage['maximum_disjoint_return_windows'],
        'reserved_year': {
            'origin': holdout['origin'],
            'terminal': holdout['terminal'],
            'sessions_required': holdout['sessions'],
            'one_completed_observed_year_is_one_trial_per_policy': True,
            'outcome_opened_at_registration': False,
        },
    }


def calculate():
    raw_protocol = (HERE / 'protocol.json').read_bytes()
    protocol = json.loads(raw_protocol)
    context = load_project_context(protocol)
    targets = [Fraction(value) for value in protocol['one_sided_exact_test']['target_probability_p']]
    alphas = [Fraction(value) for value in protocol['one_sided_exact_test']['alpha']]
    ks = protocol['one_sided_exact_test']['observed_event_count_k']
    thresholds = {}
    for p in targets:
        p_key = str(p)
        thresholds[p_key] = {}
        for alpha in alphas:
            alpha_key = str(alpha)
            thresholds[p_key][alpha_key] = {str(k): minimum_n(p, alpha, k) for k in ks}

    zero_event_bounds = {}
    unknown_bounds = {}
    for n in protocol['small_sample_n']:
        zero_event_bounds[str(n)] = {}
        unknown_bounds[str(n)] = {}
        for alpha in alphas:
            alpha_key = str(alpha)
            zero_event_bounds[str(n)][alpha_key] = upper_limit(n, 0, alpha)
            max_unknown = min(n, protocol['maximum_unresolved_outcomes_to_show'])
            unknown_bounds[str(n)][alpha_key] = {
                str(missing): upper_limit(n, missing, alpha)
                for missing in range(max_unknown + 1)
            }

    dependence = {}
    for alpha in alphas:
        with localcontext() as ctx:
            ctx.prec = 20
            upper = Decimal(1) - Decimal(alpha.numerator) / Decimal(alpha.denominator)
            percent = (upper * 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        dependence[str(alpha)] = {
            'model': 'All annual indicators equal one common Bernoulli(p) variable',
            'zero_event_probability_for_any_n': '1-p',
            'one_sided_upper_limit_after_zero_events': str(1 - alpha),
            'percent_2dp': f'{percent:.2f}%',
        }

    return {
        'protocol_sha256': sha256(raw_protocol).hexdigest(),
        'project_context': context,
        'assumptions': {
            'iid_bernoulli_trials': True,
            'one_trial': 'One completely classified annual terminal-loss outcome against the fixed USD 10000 limit',
            'unknown_outcomes': 'Worst case counts each unknown as an exceedance; no missing-at-random assumption',
            'conditional_scenario_results_are_empirical_frequency_evidence': False,
        },
        'sample_size_thresholds': thresholds,
        'zero_event_one_sided_upper_limits': zero_event_bounds,
        'worst_case_unknown_outcomes': unknown_bounds,
        'arbitrary_dependence_counterexample': dependence,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    target = HERE / 'result.json'
    payload = (json.dumps(calculate(), indent=2, ensure_ascii=False) + '\n').encode()
    if args.check:
        if target.read_bytes() != payload:
            raise SystemExit('result.json differs')
        print('result.json: OK')
    else:
        target.write_bytes(payload)
        print('result.json: written')


if __name__ == '__main__':
    main()
