"""Development checks for whole-lot allocation, loss denominators and drawdown."""

from argparse import ArgumentParser
from decimal import Decimal as D
from itertools import combinations, product
from pathlib import Path

import numpy as np

from tools.s08 import risk
from tools.s09 import partial_fill_envelope as core
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/algorithm_growth/preflight/fills'
PROTOCOL = OUT / 'protocol.json'
RESULT = OUT / 'result.json'


def pick_orders(quantities, marks, ids, limit, scores):
    """Spend up to the control's exact marked notional in the design order."""
    remaining = limit
    selected = [0] * len(marks)
    for i in sorted(range(len(marks)), key=lambda i: (scores[i], ids[i])):
        take = min(quantities[i], int(remaining // marks[i]))
        selected[i] = take
        remaining -= take * marks[i]
    assert remaining >= 0
    return selected, remaining


def outcomes(returns, quantities, marks, costs, capital, alpha, limit):
    exposure = np.array([float(q * p / capital) for q, p in zip(quantities, marks, strict=True)])
    cost = np.array([float(q * p / capital) for q, p in zip(quantities, costs, strict=True)])
    increments = -returns * exposure
    zeros = np.zeros(len(returns))
    upper, witness = core.upper_envelope(zeros, increments, 1.0, cost)
    full_transition = cost.sum()
    full_post = increments.sum(axis=1) / (1 - full_transition)
    full_pre = increments.sum(axis=1) + full_transition
    witness_transition = witness @ cost
    witness_numerator = (witness * increments).sum(axis=1)
    witness_post = witness_numerator / (1 - witness_transition)
    witness_pre = witness_numerator + witness_transition
    unfilled = core.loss(zeros, increments, 1., cost, np.zeros(len(cost)))
    np.testing.assert_array_equal(unfilled, zeros)
    np.testing.assert_allclose(witness_post, upper, atol=1e-13, rtol=0)
    pre_envelope = np.maximum(0, increments + cost).sum(axis=1)
    assert np.all(witness_pre <= pre_envelope + 1e-13)
    err = max(float(np.abs(full_pre - (full_transition + (1 - full_transition) * full_post)).max()),
              float(np.abs(witness_pre - (witness_transition + (1 - witness_transition) * witness_post)).max()))
    assert err < 1e-13

    def stats(losses):
        value = core.profile_stats(losses, alpha, limit)
        upper = risk.quantile_bounds(losses, alpha, .95).upper_one_sided
        return {**value, 'upper_VaR_one_sided95': upper, 'point_VaR_passes': value['var'] <= limit,
                'upper_VaR_passes': upper <= limit}

    return {'marked_NAV_fraction': float(exposure.sum()), 'transition_cost_NAV_fraction': float(full_transition),
            'max_execution_cash_NAV_fraction': float((cost + exposure).sum()), 'different_orders': int(sum(q > 0 for q in quantities)),
            'identity_max_error': err, 'full_fill_post': stats(full_post), 'full_fill_pre': stats(full_pre),
            'envelope_post': stats(upper), 'envelope_pre': stats(pre_envelope)}


def archived(study):
    parent = load_json(core.CONFIG)
    plan = parent['archived_case']
    release = load_json(core.gate.replay.PROTOCOL)
    settings = load_json(ROOT / release['s04_protocol'])
    rule = load_json(ROOT / release['s06_protocol'])
    config = load_json(core.GATE_CONFIG)
    archive, _, decision, batch, prices, names, law = core.read_batch(plan, settings, rule)
    ids = [key for key, _, _ in batch]
    columns = [names.index(key) for key in ids]
    design, evaluation, digest = core.simulated_sets(law[:, columns], plan, config, load_json(core.gate.PROTOCOL))
    assert digest == decision['selection_draws_sha256']
    alpha = study['denominator']['strict_confidence']
    limit = study['denominator']['strict_limit']
    capital = D(decision['signal_nav_usd'])
    available_cash = D(decision['settled_cash_on_signal_usd'])
    quantities = [int(D(qty)) for _, qty, _ in batch]
    assert all(D(qty) == units for (_, qty, _), units in zip(batch, quantities, strict=True))
    fee = D(str(config['fee_bps_per_trade_side'])) / D(10_000)
    marks = [prices[key] for key in ids]
    cost = [D(price_limit) * (1 + fee) - mark for (_, _, price_limit), mark in zip(batch, marks, strict=True)]
    standalone_loss = np.maximum(0, -design + np.array([float(k / p) for k, p in zip(cost, marks, strict=True)]))
    scores = [risk.expected_shortfall(col, alpha) for col in standalone_loss.T]
    cap = D(str(study['whole_lot']['control_uniform_fraction']))
    uniform = [int(D(q) * cap) for q in quantities]
    budget = sum(q * p for q, p in zip(uniform, marks, strict=True))
    targeted, remaining = pick_orders(quantities, marks, ids, budget, scores)
    portfolios = {'archived_full': quantities, 'uniform': uniform, 'targeted': targeted}
    results = {}
    for key, lots in portfolios.items():
        assert sum(q * (p + k) for q, p, k in zip(lots, marks, cost, strict=True)) <= available_cash
        results[key] = {'design': outcomes(design, lots, marks, cost, capital, alpha, limit),
                        'independent': outcomes(evaluation, lots, marks, cost, capital, alpha, limit)}
    eps = float(remaining / budget)
    reduction = (results['uniform']['independent']['envelope_post']['es']
                 - results['targeted']['independent']['envelope_post']['es'])
    changes = []
    for name, row in results.items():
        for method in ('full_fill', 'envelope'):
            post = row['independent'][method + '_post']
            pre = row['independent'][method + '_pre']
            changes.append({'order_policy': name, 'fill_rule': method,
                            'point_class_changed': post['point_VaR_passes'] != pre['point_VaR_passes'],
                            'upper_class_changed': post['upper_VaR_passes'] != pre['upper_VaR_passes']})
    return {'archive': file_info(archive), 'order_count': len(batch), 'design_count': len(design),
            'independent_count': len(evaluation), 'reference_NAV': str(capital), 'quantity_caps': dict(zip(ids, quantities)),
            'targeted_requested_lots': dict(zip(ids, targeted)), 'control_requested_marked_notional': str(budget),
            'candidate_requested_marked_notional': str(budget - remaining), 'relative_gap': eps,
            'within_prespecified_tolerance': eps <= study['whole_lot']['relative_budget_tolerance'],
            'independent_ES99_control_minus_targeted': reduction, 'criterion_changes': changes,
            'scenario_results': results, 'scope': 'One historical anchor and frozen model, not realized future fills'}


def drawdown(baseline, changes, fractions):
    navs = baseline + changes @ fractions
    assert np.min(navs) > 0
    return float(np.max(1 - navs / np.maximum.accumulate(navs)))


def pair_sup(numerator, num_slopes, denominator, den_slopes):
    worst_denominator = denominator + np.minimum(den_slopes, 0).sum()
    assert worst_denominator > 0
    lo = numerator / denominator
    hi = max(0., numerator + np.maximum(num_slopes, 0).sum()) / worst_denominator
    for _ in range(54):
        mid = (lo + hi) / 2
        margin = numerator - mid * denominator + np.maximum(num_slopes - mid * den_slopes, 0).sum()
        if margin > 0:
            lo = mid
        else:
            hi = mid
    return hi


def drawdown_sup(baseline, changes):
    return max(0., max(pair_sup(baseline[i] - baseline[j], changes[i] - changes[j], baseline[i], changes[i])
                        for i, j in combinations(range(len(baseline)), 2)))


def corners(buys):
    return np.array([np.zeros(len(buys)), np.ones(len(buys)), buys, ~buys], dtype=float)


def path_audit(study):
    cfg = study['drawdown']
    gross = np.array([[1, 1], [1.5, .5], [.5, 1.5], [1, 1]])
    const = np.ones(len(gross))
    slopes = .30 * (gross - 1)
    known = drawdown_sup(const, slopes)
    groups = max(drawdown(const, slopes, f) for f in corners(np.ones(2, dtype=bool)))
    brute = max(drawdown(const, slopes, np.array(f)) for f in product((0, 1), repeat=2))
    assert abs(known - brute) <= cfg['tolerance'] and known > groups
    rng = np.random.default_rng(cfg['seed'])
    max_err = 0.
    max_gap = 0.
    choices = 0
    exceeded = 0
    for case in range(cfg['random_cases']):
        count = case % 6 + 1
        buys = rng.choice([False, True], size=count)
        starts = rng.uniform(.025, .06, size=count)
        qty = np.where(buys, rng.uniform(.03, .10, size=count), -starts * rng.uniform(.30, 1, size=count))
        fees = rng.uniform(0, .0025, size=count)
        vertices = np.array(list(product((0, 1), repeat=count)))
        for _ in range(cfg['random_paths_per_case']):
            returns = np.vstack((np.zeros(count), rng.uniform(-.42, .72, size=(cfg['random_times_including_initial'] - 1, count))))
            baseline = 1 + returns @ starts
            coefficients = returns * qty - fees
            analytic = drawdown_sup(baseline, coefficients)
            brute = max(drawdown(baseline, coefficients, f) for f in vertices)
            corner = max(drawdown(baseline, coefficients, f) for f in corners(buys))
            max_err = max(max_err, abs(analytic - brute))
            max_gap = max(max_gap, analytic - corner)
            exceeded += int(analytic - corner > cfg['tolerance'])
            for fraction in rng.random((12, count)):
                assert drawdown(baseline, coefficients, fraction) <= analytic + cfg['tolerance']
            choices += len(vertices)
    assert max_err <= cfg['tolerance']
    return {'synthetic_counterexample_drawdown_all_four_corners': groups,
            'synthetic_counterexample_fixed_fill_worst_drawdown': known,
            'binary_path_fill_pairs': choices, 'random_paths': cfg['random_cases'] * cfg['random_paths_per_case'],
            'random_paths_worse_than_group_corners': exceeded, 'max_group_corner_gap': max_gap,
            'max_analytic_vs_enumeration_error': max_err,
            'scope': 'Synthetic payoff paths and fixed fill vector; no future rebalance simulation'}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    study = load_json(PROTOCOL)
    result = {'protocol': file_info(PROTOCOL), 'code': file_info(Path(__file__)),
              'archived_lots_and_denominators': archived(study), 'drawdown': path_audit(study)}
    if args.check:
        assert result == load_json(RESULT)
    else:
        save_json(RESULT, result)
    print(result['drawdown'])
    print({k: result['archived_lots_and_denominators'][k] for k in
           ('relative_gap', 'independent_ES99_control_minus_targeted', 'criterion_changes')})


if __name__ == '__main__':
    main()
