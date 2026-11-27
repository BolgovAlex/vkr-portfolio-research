"""Trace feasibility on draw 417 using its original inputs and numerical rule."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits
from tools.s09 import fixed_cohort_validation as validation
from tools.s09 import recover_fixed_cohort as correction

ALLOCATION = correction.ALLOCATION
TRACE = []
POLICY = {}
LINEAR = {}
ALLOCATE = ALLOCATION.solve_allocation
LINEAR_MODEL = ALLOCATION._linear_model
RESTORE = correction.restore_feasibility
LOCK = Path('research/completion/m05_fixed_cohort_holdout/validation_lock.json')
REPORT = Path('research/completion/m05_fixed_cohort_holdout/validation_report.json')


def extra_inputs(method, scenario_returns, probabilities, **options):
    POLICY.update(method=method, equity_cap=options.get('max_risky_weight', 1.0))
    return ALLOCATE(method, scenario_returns, probabilities, **options)


def linear_sections(excess, current, caps, risky_cap, cash_gross, fee_rate, min_gross):
    computed = LINEAR_MODEL(excess, current, caps, risky_cap, cash_gross, fee_rate, min_gross)
    LINEAR.update(names=len(current), held=len(computed[-1]), fee_rate=fee_rate)
    return computed


def trace_restoration(initial, feasible, bounds, constraints):
    candidate, diagnostics = RESTORE(initial, feasible, bounds, constraints)
    clipped = np.clip(initial, bounds.lb, bounds.ub)
    residual = constraints.A @ clipped - constraints.ub
    if diagnostics['max_linear_error'] > correction.MAX_REPAIR_VIOLATION:
        row = int(np.argmax(residual))
        names, held, fee_rate = (LINEAR[key] for key in ('names', 'held', 'fee_rate'))
        families = (['portfolio_equity_cap'] + ['issuer_cap'] * (names if fee_rate else 0) +
                    ['sale_auxiliary'] * held)
        families += ['gross_floor'] * (len(residual) - len(families))
        TRACE.append({**POLICY, 'maximum_violation_row_zero_based': row,
                      'maximum_violation_constraint': families[row],
                      'row_lhs_at_clipped_candidate': float((constraints.A @ clipped)[row]),
                      'row_upper_bound': float(constraints.ub[row]),
                      'equity_sum_candidate': float(clipped[:names].sum()),
                      'violating_constraints_by_family': {name: sum(1 for family, value in zip(families, residual) if family == name and value > ALLOCATION.WEIGHT_TOLERANCE) for name in sorted(set(families))},
                      'repair_threshold': float(correction.MAX_REPAIR_VIOLATION), **diagnostics})
    return candidate, diagnostics


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--path-receipts', required=True, type=Path)
    raw = cli.parse_args().path_receipts
    lock = json.loads(LOCK.read_text())
    report = json.loads(REPORT.read_text())
    failure, = report['failures']
    index = failure['index']
    assert sha256(json.dumps(lock, sort_keys=True).encode()).hexdigest() == report['lock_id']
    with threadpool_limits(1):
        validation.initialize(lock)
        with patch.object(ALLOCATION, 'solve_allocation', extra_inputs), patch.object(ALLOCATION, '_linear_model', linear_sections), patch.object(correction, 'restore_feasibility', trace_restoration):
            diagnostic = correction.replay_failure(index)
    assert diagnostic['status'] == 'failed' and diagnostic['error'] == failure['error']
    assert diagnostic['starts'] == lock['draws'][index]
    archived_name = f'{report["lock_id"]}-{index:04}.json'
    archived = raw / archived_name
    assert sha256(archived.read_bytes()).hexdigest() == report['path_receipts'][index]['sha256']
    original = json.loads(archived.read_text())
    assert original['numerical_repairs'] == diagnostic['numerical_repairs']
    assert len(TRACE) == 1
    print(json.dumps({'status':'diagnostic_only','draw_number_one_based': index+1,'initial_receipt_sha256':report['path_receipts'][index]['sha256'], 'failure':failure['error'],'verification':'same error and restoration diagnostics as locked run','trace':TRACE[0]}, indent=2, allow_nan=False))
