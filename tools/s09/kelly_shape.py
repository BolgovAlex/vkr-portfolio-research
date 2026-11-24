"""Isolate higher moments in cost-matched Kelly objectives on the S01 tape."""

from argparse import ArgumentParser
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from tools.s07 import allocation
from tools.s09 import m01_s01_control_bridge as bridge
from tools.s09 import m03_s01_monthly_replay as replay
from tools.s09 import m03_s01_monthly_replay_r2 as r2
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/algorithm_growth/kelly_shape'
PROTOCOL = OUT / 'protocol.json'
COEF_LIMIT = 2.0


def taylor_objective(constant, gradient, probabilities):
    def objective(point):
        net = constant + gradient @ point - 1
        utility = net - net ** 2 / 2
        return -float(probabilities @ utility), -(probabilities * (1 - net)) @ gradient
    return objective


def feasible_upper(law, max_weight, max_equity):
    caps = np.broadcast_to(max_weight, law.shape[1:])
    # Ignore fees to relax the post-fee caps. The remaining continuous
    # knapsack fills the best positive return up to each individual cap.
    best_first = np.argsort(-law, axis=1)
    ordered_returns = np.maximum(np.take_along_axis(law, best_first, axis=1), 0)
    ordered_caps = caps[best_first]
    used = np.cumsum(ordered_caps, axis=1) - ordered_caps
    quantities = np.minimum(ordered_caps, np.maximum(max_equity - used, 0))
    return 1 + float(np.sum(ordered_returns * quantities, axis=1).max())


def solve(method, law, config, current, caps, fee):
    p = np.full(len(law), 1 / len(law))
    max_equity = config['max_equity_fraction']
    original_objective = allocation._objective_and_gradient
    original_minimize = allocation.minimize

    def choose_objective(native, constant, gradient, probabilities, gamma, floor):
        if method == 'taylor2':
            return taylor_objective(constant, gradient, probabilities)
        return original_objective(native, constant, gradient, probabilities, gamma, floor)

    def refine(*args, **kwargs):
        return original_minimize(*args, **{**kwargs, 'options': {**kwargs['options'], 'ftol': 1e-14, 'maxiter': 900}})

    bound = feasible_upper(law, caps, max_equity)
    if method == 'taylor2' and bound >= COEF_LIMIT:
        raise ValueError(f'Taylor2 requires increasing utility on the feasible gross range, upper bound {bound:.9g}')
    native_method = 'kelly' if method == 'log' else 'markowitz'
    with patch.object(allocation, '_objective_and_gradient', choose_objective):
        def optimize():
            return allocation.solve_allocation(native_method, law, p, gamma=1, max_weight=caps,
                                               max_risky_weight=max_equity, current_weights=current, fee_rate=fee)
        result = optimize()
        retried = result.status == 'solver_failed' and result.optimality_gap is not None
        if retried:
            with patch.object(allocation, 'minimize', refine):
                result = optimize()
    if result.success:
        gross = allocation.portfolio_gross(law, result.weights, current_weights=current, fee_rate=fee)
        scores = objectives(gross)
        result = replace(result, objective=scores[method])
    return result, {'numerical_retry': retried, 'feasible_gross_upper_bound': bound}


def objectives(gross):
    net = gross - 1
    markowitz = float(net.mean() - net.var() / 2)
    taylor = float((net - net ** 2 / 2).mean())
    np.testing.assert_allclose(taylor, markowitz - float(net.mean()) ** 2 / 2, atol=2e-15, rtol=0)
    floor = min(1., float(gross.min()))
    remainder = float(np.log1p(net).mean() - taylor)
    bound = float(np.mean(np.abs(net) ** 3) / (3 * floor ** 3))
    assert abs(remainder) <= bound + 1e-15
    return {'log': float(np.log(gross).mean()), 'taylor2': taylor, 'markowitz1': markowitz,
            'mean_squared_half': float(net.mean()) ** 2 / 2, 'remainder': remainder, 'remainder_bound': bound,
            'min_gross': float(gross.min()), 'max_gross': float(gross.max())}


def reflected_pair(law):
    mean = law.mean(axis=0)
    deviations = law - mean
    reflected = mean - deviations
    scale = 1.
    if reflected.min() < -1:
        distance = np.abs(deviations)
        scale = min(1., float(np.min(np.divide(mean + .99, distance, out=np.full_like(distance, np.inf),
                                                where=distance > 0))))
        assert scale > 0
    original, reflected = mean + scale * deviations, mean - scale * deviations
    np.testing.assert_allclose(original.mean(axis=0), reflected.mean(axis=0), atol=2e-15, rtol=0)
    np.testing.assert_allclose(np.cov(original, rowvar=False, ddof=0), np.cov(reflected, rowvar=False, ddof=0),
                               atol=3e-15, rtol=0)
    assert min(original.min(), reflected.min()) >= -1
    return original, reflected, scale


def fit_points(law, config, fee, initial=None, caps=None):
    current = np.zeros(law.shape[1]) if initial is None else initial
    caps = config['max_name_fraction'] if caps is None else caps
    points = {}
    for method in ('log', 'taylor2', 'markowitz1'):
        state, extra = solve(method, law, config, current, caps, fee)
        if not state.success:
            raise RuntimeError(f'{method}: {state.status}: {state.message}')
        gross = allocation.portfolio_gross(law, state.weights, current_weights=current, fee_rate=fee)
        points[method] = {'weights': state.weights.tolist(), 'objective_gap_certificate': state.optimality_gap,
                          'equity_fraction': float(np.sum(state.weights)), 'fee_fraction': state.fee_fraction,
                          'objectives': objectives(gross), **extra}
    return points


def l1(before, after):
    return float(np.abs(np.asarray(before['weights']) - np.asarray(after['weights'])).sum())


def fit_shape_case(law, config, fee):
    base = fit_points(law, config, fee)
    original, reflection, scale = reflected_pair(law)
    leading = base if scale == 1 else fit_points(original, config, fee)
    mirror = fit_points(reflection, config, fee)
    sym_state, _ = solve('log', np.concatenate((original, reflection)), config, np.zeros(law.shape[1]),
                         config['max_name_fraction'], fee)
    if not sym_state.success:
        raise RuntimeError(f'symmetric exact log: {sym_state.status}: {sym_state.message}')
    sym = {'weights': sym_state.weights.tolist()}
    metrics = {}
    for method in base:
        metrics[f'{method}_reflection_l1'] = l1(leading[method], mirror[method])
    for method in ('taylor2', 'markowitz1'):
        # Exact gradients describe the same problem. Sparse weights may have multiple optima.
        original_scores = []
        for point in (leading[method], mirror[method]):
            gross = allocation.portfolio_gross(original, point['weights'], fee_rate=fee)
            reflected_gross = allocation.portfolio_gross(reflection, point['weights'], fee_rate=fee)
            equal = objectives(gross)[method]
            np.testing.assert_allclose(equal, objectives(reflected_gross)[method], atol=5e-15, rtol=0)
            original_scores.append(equal)
        assert abs(original_scores[0] - original_scores[1]) <= 2 * allocation.OPTIMALITY_TOLERANCE
    for arm in ('taylor2', 'markowitz1'):
        metrics[f'log_vs_{arm}_l1'] = l1(base['log'], base[arm])
        metrics[f'{arm}_log_regret'] = base['log']['objectives']['log'] - base[arm]['objectives']['log']
    bound = (base['log']['objectives']['remainder_bound'] + base['taylor2']['objectives']['remainder_bound']
             + base['taylor2']['objective_gap_certificate'])
    assert metrics['taylor2_log_regret'] <= bound + 2e-15
    metrics['taylor2_log_regret_upper_bound'] = bound
    metrics['log_to_sym_l1'] = l1(leading['log'], sym)
    robust_growth = {}
    for method, point in [('log', leading['log']), ('taylor2', leading['taylor2']), ('sym_log', sym)]:
        scores = [objectives(allocation.portfolio_gross(tape, point['weights'], fee_rate=fee))['log']
                  for tape in (original, reflection)]
        robust_growth[method] = {'original': scores[0], 'reflection': scores[1], 'worst_shape': min(scores)}
    return {'reflection_scale': scale, 'base': base, 'paired': {'original': leading, 'reflection': mirror},
            'shape_growth': robust_growth, 'metrics': metrics}


def finite_control():
    config = {'max_name_fraction': 1., 'max_equity_fraction': .9}
    fee = .001
    law = np.array([-.23, .07, .19])[:, None]
    original, mirrored, scale = reflected_pair(law)
    assert scale == 1
    values = np.linspace(0, .9, 100_001)
    values = values[values <= .9 * (1 - fee * values)]
    solutions = []
    for tape in (original, mirrored):
        gross = 1 + values[:, None] * (tape[:, 0] - fee)
        standalone = {'log': np.log(gross).mean(axis=1),
                      'taylor2': ((gross - 1) - (gross - 1) ** 2 / 2).mean(axis=1),
                      'markowitz1': (gross - 1).mean(axis=1) - gross.var(axis=1) / 2}
        points = fit_points(tape, config, fee)
        for method, utility in standalone.items():
            np.testing.assert_allclose(points[method]['weights'][0], values[np.argmax(utility)], atol=7e-5, rtol=0)
        solutions.append({k: v['weights'][0] for k, v in points.items()})
    assert abs(solutions[0]['log'] - solutions[1]['log']) > .005
    np.testing.assert_allclose(solutions[0]['taylor2'], solutions[1]['taylor2'], atol=2e-6, rtol=0)
    return {'independent_grid_points': len(values), 'optimum_weights': solutions}


def cash_experiment(config, rule, forecasts):
    _, tape = bridge.entry.stage_inputs()
    windows = bridge.development.scenario_windows(tape[2], rule, bridge.entry.START, bridge.entry.END)
    cases = {}
    for day, (names, history) in windows.items():
        dated = forecasts[str(day)]
        assert tuple(dated.index) == names
        known = dated.notna().to_numpy()
        law = bridge.scenario_law(bridge.gate.replay.blocks(history, rule, recent=False)[:, known], dated[known].to_numpy())
        case = fit_shape_case(law, config, .001)
        cases[str(day)] = {'keys': list(dated.index[known]), 'blocks': len(law), 'sleeve': 'cash_reset', **case}
        print(day, len(cases[str(day)]['keys']), case['reflection_scale'], flush=True)
    return {'synthetic_control': finite_control(), 'cases': cases}


def live_target(method, _gamma, context, mean, config, held, prices, nav, fee):
    names, _, raw, *_ = context
    assert tuple(mean.index) == names
    selected = mean.notna().to_numpy()
    eligible = tuple(mean.index[selected])
    exits = sorted(held.keys() - set(eligible))
    law = bridge.scenario_law(raw[:, selected], mean[selected].to_numpy())
    reflection_used = False
    choice = 'taylor2' if method == 'markowitz' else 'log'
    if method == 'kelly':
        _, reflected, scale = reflected_pair(law)
        if scale == 1:
            law = np.concatenate((law, reflected))
            reflection_used = True
    augmented = np.column_stack((law, np.zeros((len(law), len(exits)))))
    current = np.array([float(held[key] * prices[key] / nav) if key in held else 0 for key in (*eligible, *exits)])
    caps = np.array([config['max_name_fraction']] * len(eligible) + [0.] * len(exits))
    state, audit = solve(choice, augmented, config, current, caps, float(fee))
    weights = np.zeros(len(names))
    if state.success:
        assert not np.any(state.weights[len(eligible):])
        weights[selected] = state.weights[:len(eligible)]
    return weights, {**audit, 'status': state.status, 'message': state.message if not state.success else None,
                     'mode': 'taylor2' if method == 'markowitz' else 'sym_log', 'reflection_used': reflection_used,
                     'certificate': state.optimality_gap, 'fee_fraction': state.fee_fraction,
                     'held_exits': exits, 'eligible_count': len(eligible)}


def live_experiment():
    fee = replay.fee_case
    original_overlay = fee.holding.stable_avgo

    def overlay(tape):
        alias_tape, proof = original_overlay(tape)
        corrected, _ = r2.retained.apply(alias_tape)
        assert corrected[2] is tape[2] and corrected[3] is tape[3]
        return corrected, proof

    with patch.object(replay, 'target', live_target), patch.object(fee.holding, 'stable_avgo', overlay):
        experiment = replay.run(3)
    baseline_paths = {k: r2.OUT / f'gamma_{k}.json.gz' for k in (1, 3)}
    references = {k: fee.metrics.read_archive(v) for k, v in baseline_paths.items()}
    baseline = references[3]['rerun']
    reference_counts = references[3]['selection_draws_match_baseline']
    for arm, count in experiment['selection_draws_match_baseline'].items():
        assert 0 < count <= reference_counts[arm]
    runs = {'log': baseline['methods']['kelly'], 'markowitz1': references[1]['rerun']['methods']['markowitz'],
            'taylor2': experiment['rerun']['methods']['markowitz'], 'sym_log': experiment['rerun']['methods']['kelly']}
    plan, inference = fee.require_protocol()
    end, start = plan['last_execution'], plan['first_signal']
    sessions, schedule = fee.metrics.calendar_schedule(fee.CALENDAR, end)
    outcomes = {}
    for comparison in (('taylor2', 'log'), ('log', 'sym_log'), ('markowitz1', 'log')):
        key = f'{comparison[1]}_minus_{comparison[0]}'
        incomplete = {k: runs[k]['stop'] for k in comparison if runs[k]['stop'] or runs[k]['last_mark'] != end}
        if incomplete:
            outcomes[key] = {'status': 'incomplete', 'stops': incomplete}
            continue
        with localcontext() as money, patch.object(fee.metrics, 'FEE', Decimal('.001')):
            money.prec = 60
            result = fee.metrics.compare(runs, comparison, sessions, schedule, start, end,
                                         Decimal(plan['starting_capital_usd']), expected_periods=24, years=2,
                                         recorded=baseline['completed_months_schedule'])
            result['inference'] = fee.metrics.interval_receipt(result['complete_post_execution_periods'], inference)
            result['guardrail_references'] = fee.metrics.guardrail_receipt(result, {
                'guardrail_differences_annual_turnover_pp': 25, 'guardrail_differences_drawdown_pp': 5,
            })
        outcomes[key] = {'status': 'complete_conditional_development', **result}
    return {'outputs': outcomes, 'rerun': experiment['rerun'],
            'baseline': {str(k): file_info(path) for k, path in baseline_paths.items()}}


def run(section):
    base = load_json(bridge.gate.replay.PROTOCOL)
    files = [PROTOCOL, Path(__file__), ROOT / base['path_protocol'], ROOT / base['s06_protocol'],
             replay.PROTOCOL, replay.FORECASTS, replay.FORECAST_REPORT, Path(allocation.__file__),
             Path(replay.__file__), r2.PROTOCOL, r2.EVIDENCE, bridge.gate.released.MANIFEST]
    with threadpool_limits(limits=1):
        if section == 'cash':
            results = cash_experiment(load_json(files[2]), load_json(files[3]), replay.forecasts(load_json(replay.PROTOCOL)))
        else:
            results = live_experiment()
    return {'protocol': load_json(PROTOCOL)['id'], 'section': section, 'inputs': [file_info(p) for p in files], **results}


def payload(result):
    return (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--section', choices=['cash', 'live'], required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.section)
    path = OUT / f'{args.section}.json.gz'
    data = payload(result)
    if args.check:
        assert data == gzip.decompress(path.read_bytes())
    else:
        path.write_bytes(gzip.compress(data, mtime=0))
    print(path.name, flush=True)


if __name__ == '__main__':
    main()
