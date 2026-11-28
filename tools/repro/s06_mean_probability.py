"""Audit whether S06 can reweight frozen scenarios while preserving every mean."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import time

import numpy as np
from scipy.optimize import linprog
from threadpoolctl import threadpool_limits

from tools import s06_scenarios as s06
from tools.stage_close.s03 import file_info, load_json, save_json


# All finite float64 values have denominators that are powers of two.
PRIME = 2_147_483_647
POWERS_OF_TWO = np.array([pow(2, max(1, exponent) - 1075, PRIME) for exponent in range(2047)], dtype=np.int64)
TOLERANCE = 1e-9


def exact_residues(values):
    bits = np.ascontiguousarray(values, dtype=np.float64).view(np.uint64)
    exponent = ((bits >> 52) & 2047).astype(np.int64)
    if (exponent == 2047).any():
        raise ValueError('Exact rank requires finite binary64 values')
    mantissa = (bits & ((1 << 52) - 1)).astype(np.int64)
    mantissa += (exponent != 0) * (1 << 52)
    signed = np.where(bits >> 63 == 0, mantissa, -mantissa)
    return ((signed % PRIME) * POWERS_OF_TWO[exponent]) % PRIME


def ranks(augmented):
    """Return modular rank before and after the last column is added."""
    matrix = exact_residues(augmented)
    row_count, column_count = matrix.shape
    rank = 0
    for column in range(column_count):
        if column == column_count - 1:
            before = rank
        if rank == row_count:
            continue
        nonzero = np.flatnonzero(matrix[rank:, column])
        if not len(nonzero):
            continue
        pivot = rank + nonzero[0]
        matrix[[rank, pivot]] = matrix[[pivot, rank]]
        inverse = pow(int(matrix[rank, column]), -1, PRIME)
        matrix[rank, column:] = (matrix[rank, column:] * inverse) % PRIME
        multiples = matrix[rank + 1:, column].copy()
        tail = matrix[rank + 1:, column:]
        tail[:] = (tail - multiples[:, None] * matrix[rank, column:]) % PRIME
        rank += 1
    return before, rank


def solve_endpoint(moment_matrix, event, reference, sign):
    equality = moment_matrix.T
    target = equality @ reference
    result = linprog(sign * event, A_eq=equality, b_eq=target, bounds=(0, None), method='highs',
                     options={'primal_feasibility_tolerance': 1e-10, 'dual_feasibility_tolerance': 1e-10})
    if not result.success:
        raise RuntimeError(f'Probability endpoint unresolved: {result.message}')
    error = float(np.max(np.abs(equality @ result.x - target)))
    if error > TOLERANCE or result.x.min() < -TOLERANCE:
        raise ValueError('Endpoint fails the independent weight and mean checks')
    return {'probability': float(event @ result.x), 'max_moment_error': error,
            'minimum_weight': float(result.x.min())}


def analyze(returns, weights, event):
    n = len(returns)
    moment_matrix = np.column_stack((np.ones(n), returns))
    rank_a, rank_plus_event = ranks(np.column_stack((moment_matrix, event)))
    weights = weights / weights.sum()
    probability = float(event @ weights)
    report = {'scenario_rows': n, 'securities': returns.shape[1], 'rank_a_mod_p': rank_a,
              'rank_augmented_mod_p': rank_plus_event, 'baseline_probability': probability,
              'scenario_return_sha256': sha256(returns.tobytes()).hexdigest()}
    if rank_a == n:
        report['status'] = 'unique_weights'
        report['min_singular_value_a'] = float(np.linalg.svd(moment_matrix, compute_uv=False)[-1])
        return report
    if np.all(event == event[0]):
        report['status'] = 'constant_event'
        return report
    exact_rank = rank_a == min(moment_matrix.shape)
    if exact_rank and rank_plus_event > rank_a:
        report['status'] = 'varying_probability'
        lower = solve_endpoint(moment_matrix, event, weights, 1)
        upper = solve_endpoint(moment_matrix, event, weights, -1)
        assert lower['probability'] <= probability + TOLERANCE and probability <= upper['probability'] + TOLERANCE
        report.update(lower=lower, upper=upper)
        return report
    report['status'] = 'unresolved'
    return report


def check_formulas():
    values = np.array([0, -0.125, 0.1, 1.0, np.nextafter(0.0, 1.0), np.finfo(float).max])
    expected = []
    for value in values:
        numerator, denominator = float(value).as_integer_ratio()
        expected.append((numerator * pow(denominator, -1, PRIME)) % PRIME)
    np.testing.assert_array_equal(exact_residues(values), expected)
    fixed = analyze(np.array([[-1.0], [1.0]]), np.full(2, 0.5), np.array([1.0, 0.0]))
    assert fixed['status'] == 'unique_weights'
    flexible = analyze(np.array([[-1.0], [0.0], [1.0]]), np.full(3, 1/3), np.array([1.0, 0.0, 0.0]))
    assert flexible['status'] == 'varying_probability'
    np.testing.assert_allclose([flexible['lower']['probability'], flexible['upper']['probability']], [0, 0.5], atol=1e-12)


def run():
    started = time.perf_counter()
    check_formulas()
    protocol = load_json(s06.PROTOCOL)
    calendar, roster, matrix, input_files = s06.load_frozen_inputs(protocol)
    history_size = protocol['historical_sessions']
    params = (protocol['horizon_sessions'], protocol['recency_half_life_sessions'], protocol['common_mean_shrinkage'])
    evidence = []
    for signal, names in roster.groupby('signal_date', sort=True):
        end = calendar.index.get_loc(signal)
        first = end - history_size + 1
        assert first >= 0 and calendar.at[signal, 'is_month_end']
        start_rows = calendar.iloc[first:end + 1]
        assert start_rows.daily_bar_available_at_utc.le(calendar.at[signal, 'signal_at_utc']).all()
        history = matrix[names.provider_ticker].iloc[first:end + 1].to_numpy(copy=True)
        if not np.isfinite(history).all() or not (history > 0).all():
            evidence.append({'signal_date': signal.date().isoformat(), 'status': 'invalid_past_input'})
            continue
        for variant, (returns, weights) in zip(protocol['alternatives'], s06.joint_blocks(history, *params)):
            event = s06.severe_joint_decline(returns).astype(np.float64)
            report = analyze(returns, weights, event)
            evidence.append({'signal_date': signal.date().isoformat(), 'variant': variant, **report})
    return {'scope': 'all S06 v1 development signals using each signal past prefix',
            'inputs': [*input_files, file_info(s06.PROTOCOL), file_info(Path(s06.__file__)), file_info(Path(__file__))],
            'prime': PRIME, 'mean_and_mass_check_tolerance': TOLERANCE,
            'status_counts': dict(Counter(row['status'] for row in evidence)),
            'signal_count': len({row['signal_date'] for row in evidence}),
            'reserved_outcomes_read': False, 'elapsed_seconds': round(time.perf_counter() - started, 3),
            'rows': evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        save_json(args.output, run())


if __name__ == '__main__':
    main()
