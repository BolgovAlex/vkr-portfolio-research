"""Compute the exact feasible retention interval for a delayed, sell-only drawdown guard."""

from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s07.allocation import solve_allocation
from tools.s08.simulation import origin_inputs
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/studies/delayed_drawdown_guard'
TOL = 1e-10


def affine_marks(paths, weights, peak, execution, fee, executable):
    """Return V(r) = intercept + slope * r for fractional sales of existing units only."""
    value = paths @ weights
    sellable = paths @ (weights * executable)
    proceeds = sellable[:, execution] * (1 - fee)
    cash = 1 - weights.sum()
    prior = np.column_stack([np.full(len(paths), peak), cash + value[:, :execution + 1]])
    # Duplicate the execution close: before the order, then after its fee.
    intercept = np.column_stack([prior, cash + value[:, execution:] - sellable[:, execution:] + proceeds[:, None]])
    slope = np.column_stack([np.zeros_like(prior), sellable[:, execution:] - proceeds[:, None]])
    return intercept, slope, prior


def retention_interval(intercept, slope, maximum_drawdown):
    earlier, later = np.triu_indices(intercept.shape[1], k=1)
    retained_peak = 1 - maximum_drawdown
    residual = intercept[:, later] - retained_peak * intercept[:, earlier]
    gradient = slope[:, later] - retained_peak * slope[:, earlier]
    up, down = gradient > TOL, gradient < -TOL
    if (residual[~(up | down)] < -TOL).any():
        return None
    lower = max(0., float(np.max(-residual[up] / gradient[up], initial=-np.inf)))
    upper = min(1., float(np.min(-residual[down] / gradient[down], initial=np.inf)))
    return (lower, upper) if lower <= upper else None


def drawdowns(marks):
    return (1 - marks / np.maximum.accumulate(marks, axis=1)).max(axis=1)


def verify_small_cases():
    intercept = np.array([[1., 1., .92]])
    slope = np.array([[0., 0., -.2]])
    np.testing.assert_allclose(retention_interval(intercept, slope, .15), (0, .35))
    # Fee at the close can impose a lower limit on retention even when sales reduce later risk.
    intercept = np.array([[1., 1., .84, .91]])
    slope = np.array([[0., 0., .02, -.1]])
    np.testing.assert_allclose(retention_interval(intercept, slope, .15), (.5, .6))
    assert retention_interval(np.array([[1., .8, .95]]), np.zeros((1, 3)), .15) is None
    assert retention_interval(np.array([[1., 1.2, .99]]), np.zeros((1, 3)), .15) is None
    marks, sensitivity, prior = affine_marks(np.array([[[1.], [.9], [.8]]]), np.array([.5]),
                                             1, 1, .01, np.ones(1, dtype=bool))
    np.testing.assert_allclose(marks[0], [1, 1, .95, .9455, .9455])
    np.testing.assert_allclose((marks + sensitivity)[0], [1, 1, .95, .95, .9])
    np.testing.assert_allclose(prior[0], [1, 1, .95])


def run():
    verify_small_cases()
    protocol_path = OUT / 'protocol.json'
    rule = load_json(protocol_path)
    horizon = rule['monitor_sessions']
    fee = rule['fee_per_side']
    cap = rule['maximum_drawdown']
    rows = []
    inputs = {}
    for signal in rule['origins']:
        context, receipts = origin_inputs(signal)
        for receipt in receipts:
            inputs[receipt['path']] = receipt
        prices = context['history']
        history_blocks = np.stack([prices[start:start + horizon + 1] / prices[start]
                                   for start in range(len(prices) - horizon)])
        for method in rule['allocators']:
            initial = solve_allocation(method, context['optimization_law'], context['probabilities'],
                                       max_weight=rule['name_cap'], max_risky_weight=rule['equity_cap'],
                                       fee_rate=fee, gamma=rule['markowitz_gamma'])
            assert initial.success and initial.weights.sum() > 0
            weights = initial.weights
            for delay in rule['execution_delays_sessions']:
                for drawdown in rule['signal_drawdowns']:
                    for case in rule['execution_cases']:
                        tradable = np.ones(len(weights), dtype=bool)
                        if case == 'largest_holding_blocked':
                            tradable[weights.argmax()] = False
                        intercept, slope, prior = affine_marks(history_blocks, weights, 1 / (1 - drawdown),
                                                               delay, fee, tradable)
                        result = retention_interval(intercept, slope, cap)
                        early_breach = drawdowns(prior) > cap + TOL
                        hold_breach = drawdowns(intercept + slope) > cap + TOL
                        sell_breach = drawdowns(intercept) > cap + TOL
                        assert (hold_breach | early_breach).sum() == hold_breach.sum()
                        assert (sell_breach | early_breach).sum() == sell_breach.sum()
                        grid_feasible = np.array([np.max(drawdowns(intercept + value * slope)) <= cap + TOL
                                                  for value in np.linspace(0, 1, 101)])
                        row = {'signal': signal, 'method': method, 'execution': case, 'delay': delay,
                               'signal_drawdown': drawdown, 'equity_share': weights.sum(), 'paths': len(prior),
                               'hold_breach_paths': hold_breach.sum(), 'sell_breach_paths': sell_breach.sum(),
                               'pre_execution_breach_paths': early_breach.sum()}
                        if result is None:
                            assert not grid_feasible.any()
                            row['status'] = 'breach_before_order' if early_breach.any() else 'infeasible_with_sale'
                        else:
                            low, high = result
                            assert np.max(drawdowns(intercept + high * slope)) <= cap + TOL
                            assert not grid_feasible.any() or np.linspace(0, 1, 101)[grid_feasible].max() <= high + TOL
                            if high < 1 - 1e-7:
                                assert np.max(drawdowns(intercept + min(1., high + 1e-7) * slope)) > cap
                            row.update(status='hold_admissible' if high >= 1 - TOL else 'reduce',
                                       min_retention=low, max_retention=high)
                        rows.append(row)
    cases = pd.DataFrame(rows)
    assert len(cases) == 96
    csv = cases.to_csv(index=False, float_format='%.12g', lineterminator='\n')
    result = {'status_counts': cases.status.value_counts().to_dict(), 'initial_cases': len(cases),
              'status_by_delay': pd.crosstab(cases.delay.astype(str), cases.status).to_dict(orient='index'),
              'closed_form_and_grid_checks': len(cases), 'inputs': [file_info(protocol_path), *inputs.values()],
              'code': [file_info(Path(__file__)),
                       file_info(ROOT / 'tools/s08/simulation.py'), file_info(ROOT / 'tools/s07/allocation.py')]}
    return csv, result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        csv, result = run()
    csv_path, result_path = OUT / 'cases.csv', OUT / 'result.json'
    if args.check:
        assert csv_path.read_bytes() == csv.encode('utf8')
        assert load_json(result_path) == result
    else:
        csv_path.write_bytes(csv.encode('utf8'))
        save_json(result_path, result)
    print(result['status_counts'], result['status_by_delay'])


if __name__ == '__main__':
    main()
