"""Check native execution causality and raw objective bounds in wide M03."""

from argparse import ArgumentParser
from datetime import date
from decimal import localcontext
from functools import lru_cache
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.optimize import linprog
from threadpoolctl import threadpool_limits

from tools.s09 import m03_wide_development as development
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = development.OUT / 'causality.json'
END = date(2020, 2, 3)
INTERIM = date(2020, 1, 31)


def check_objectives(design, config):
    """Bound attainable improvements by independently maximizing each gradient."""
    _, _, _, _, targets, factors, _ = design
    returns = factors[:, -1]
    fee = config['fee_bps_per_trade_side'] / 10_000
    name_cap = config['max_name_fraction']
    total_cap = config['max_equity_fraction']
    gamma = config['markowitz_gamma']
    net_returns = returns - fee
    n = returns.shape[1]
    min_gross = 1e-9
    rows = np.vstack((np.eye(n) + name_cap * fee, np.full(n, 1 + total_cap * fee),
                      np.full(n, 1 + fee), -net_returns))
    limits = np.r_[np.full(n, name_cap), total_cap, 1., np.full(len(returns), 1 - min_gross)]
    result = {}
    for method in ('markowitz', 'kelly'):
        weights = targets[method]
        profit = net_returns @ weights
        gross = 1 + profit
        assert (weights >= 0).all() and (gross >= min_gross).all()
        assert (rows @ weights <= limits + 1e-9).all()
        if method == 'markowitz':
            centered = profit - profit.mean()
            objective = profit.mean() - gamma * (centered @ centered) / (2 * len(profit))
            gradient = net_returns.mean(axis=0) - gamma * (centered @ net_returns) / len(profit)
        else:
            objective = np.log(gross).mean()
            gradient = (net_returns / gross[:, None]).mean(axis=0)
        bound = linprog(-gradient, A_ub=rows, b_ub=limits, bounds=(0, None), method='highs')
        assert bound.success, bound.message
        improvement = max(float(gradient @ (bound.x - weights)), 0.)
        assert improvement <= gate.replay.allocation.OPTIMALITY_TOLERANCE, (method, improvement)
        result[method] = {'objective': round(float(objective), 13),
                          'upper_bound_on_improvement': round(improvement, 13),
                          'minimum_scenario_gross': round(float(gross.min()), 13)}
    return result


def run():
    protocol = load_json(development.PROTOCOL)
    risk_protocol = load_json(gate.PROTOCOL)
    plan = load_json(gate.replay.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    config = load_json(ROOT / plan['path_protocol'])
    scenario_rule = load_json(ROOT / plan['s06_protocol'])
    profile = config['profiles'][protocol['profile']]
    tape, windows = gate.shared_inputs(settings, scenario_rule, END)
    tape, settings = gate.through(tape, settings, END)
    indices = {day: index for index, day in enumerate(windows)}
    seeds = {day: risk_protocol['evaluation_seed'] + 100 * index for day, index in indices.items()}

    @lru_cache(maxsize=2)
    def design_at(day):
        return gate.design_for(windows[day], scenario_rule, config, risk_protocol['selection_seed'] + indices[day])

    engine = gate.replay.ENGINE.replay
    verifier = gate.replay.VERIFIER.reconcile

    def trial(method, mutation=None):
        # Each arm begins with an empty order cache so the post-shock signal
        # cannot reuse a prior decision from the baseline arm.
        schedule = development.schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
        with (patch.object(gate, 'choose_orders', schedule),
              patch.object(gate, 'independent_assess', development.active_independent_assess),
              patch.object(gate.replay.ENGINE, 'replay', lambda *a, **kw: engine(*a, **kw, mutation=mutation)),
              patch.object(gate.replay.VERIFIER, 'reconcile', lambda *a, **kw: verifier(*a, **kw, mutation=mutation))):
            return gate.ledger_case(method, tape, settings, design_at, seeds.__getitem__, risk_protocol['grid'], config, profile)

    outcomes, initial_batches = {}, {}
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        objectives = check_objectives(design_at(gate.ORIGIN), config)
        subspace = development.optimize_check(config, profile)
        for method in ('markowitz', 'markowitz_quarterly'):
            trace, audit, daily, decisions = trial(method)
            first_buy = next(row for row in trace[2] if row[2] > 0)
            execution, key, quantity, price, commission = first_buy
            altered, altered_audit, altered_daily, _ = trial(method, (execution, key))
            prior_orders = [row for row in trace[1] if row[0] < execution]
            prior_marks = [row for row in trace[3] if row[0] < execution]
            prior_accounts = [row for row in daily if row['date'] < execution]
            assert prior_orders == [row for row in altered[1] if row[0] < execution]
            assert prior_marks == [row for row in altered[3] if row[0] < execution]
            assert prior_accounts == [row for row in altered_daily if row['date'] < execution]
            assert not any(row[:2] == (execution, key) for row in altered[2])
            original_refusals = trace[0]['refusals'].get('outside_presubmitted_limit', 0)
            altered_refusals = altered[0]['refusals'].get('outside_presubmitted_limit', 0)
            assert altered_refusals > original_refusals
            assert len(daily) == len(altered_daily) and daily[-1]['date'] == altered_daily[-1]['date'] == END
            assert gate.D(audit['maximum_nav_error_usd']) == gate.D(altered_audit['maximum_nav_error_usd']) == 0
            initial_batches[method] = prior_orders
            interim_targets, interim_audit = decisions[INTERIM]
            interim_orders = next(orders for day, _, orders in trace[1] if day == INTERIM)
            interim_fills = [row for row in trace[2] if row[0] == END]
            if method == 'markowitz_quarterly':
                assert interim_audit['status'] == 'quarterly_hold_passed_both_checks'
                assert interim_targets is None and not interim_orders and not interim_fills
            else:
                assert interim_orders and interim_fills
            outcomes[method] = {
                'prior_orders_sha256': gate.ledger_hash(prior_orders),
                'prior_marks_sha256': gate.ledger_hash(prior_marks),
                'prior_nav_usd': str(prior_accounts[-1]['nav_usd']),
                'refused_original_fill': [str(execution), key, str(quantity), str(price), str(commission)],
                'price_limit_refusals_before_and_after': [original_refusals, altered_refusals],
                'reconciled_marks_before_and_after': [len(daily), len(altered_daily)],
                'max_nav_error_usd_before_and_after': [audit['maximum_nav_error_usd'], altered_audit['maximum_nav_error_usd']],
                'interim_signal': str(INTERIM), 'interim_status': interim_audit['status'],
                'interim_orders': len(interim_orders), 'interim_fills': len(interim_fills),
            }
    assert initial_batches['markowitz'] == initial_batches['markowitz_quarterly']
    stock_inputs, stock_code = gate.replay.joint.stage_receipts(tape[-1])
    receipts = {row['path']: row for row in [*stock_inputs, *stock_code, *map(file_info, (
        development.PROTOCOL, gate.PROTOCOL, gate.replay.PROTOCOL, ROOT / plan['path_protocol'],
        ROOT / plan['s06_protocol'], gate.released.ADMISSIONS, gate.released.BARS, gate.released.WINDOWS,
        gate.released.MANIFEST, gate.replay.s06_scenarios.CALENDAR, Path(gate.__file__), Path(__file__),
    ))]}
    return {
        'scope': 'Native next-close execution and independent account replay, both order schedules, exact S04 inputs.',
        'last_session': str(END), 'profile': protocol['profile'], 'shock_multiplier': 1.2,
        'paths_design': config['selection_paths'], 'paths_validation': config['evaluation_paths'],
        'seeds_by_signal': {str(day): [risk_protocol['selection_seed'] + indices[day], seeds[day]] for day in windows},
        'raw_objective_checks_at_origin': objectives, 'active_subspace_check': subspace, 'methods': outcomes,
        'receipts': list(receipts.values()),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(run(), indent=2, allow_nan=False) + '\n'
    if args.check:
        assert OUT.read_text(encoding='utf-8') == payload, OUT
        print('PASS: native wide M03 causality and objective checks')
    else:
        OUT.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
