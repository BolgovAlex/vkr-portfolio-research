"""Minimize conditional partial-fill CVaR and retain a design profit floor."""

from argparse import ArgumentParser
from decimal import Decimal
from pathlib import Path

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, eye, hstack, vstack

from tools.s08 import risk
from tools.s09 import partial_fill_envelope as core
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/algorithm_growth/preflight/fills'
PROTOCOL = OUT / 'cvar_protocol.json'
RESULT = OUT / 'cvar_result.json'


def solve(design, returns, affordable, control, caps, cash):
    paths, assets = design.shape
    # Each realized terminal path contributes max(0, cost - return) per submitted share.
    primary = hstack((csr_matrix(design), -np.ones((paths, 1)), -eye(paths)), format='csr')
    limits = csr_matrix(np.vstack((-returns.mean(axis=0), affordable)))
    limits = hstack((limits, csr_matrix((2, paths + 1))), format='csr')
    budget = control.sum()
    expected_net = returns.mean(axis=0) @ control
    exact_nominal = csr_matrix(np.r_[np.ones(assets), np.zeros(paths + 1)][None, :])
    solution = linprog(np.r_[np.zeros(assets), 1., np.full(paths, 1 / (paths * .01))],
                       A_ub=vstack((primary, limits), format='csr'), b_ub=np.r_[np.zeros(paths), -expected_net, cash],
                       A_eq=exact_nominal, b_eq=[budget], bounds=[*zip(np.zeros(assets), caps, strict=True),
                                                                  (0, None), *((0, None),) * paths], method='highs')
    assert solution.success, solution.message
    weights = solution.x[:assets]
    assert np.all(weights >= 0) and np.all(weights <= caps + 1e-9)
    assert abs(weights.sum() - budget) < 1e-8 and affordable @ weights <= cash + 1e-8
    assert returns.mean(axis=0) @ weights >= expected_net - 1e-8
    np.testing.assert_allclose(solution.fun, risk.expected_shortfall(design @ weights, .99), atol=2e-8, rtol=0)
    return weights, float(solution.fun)


def evaluate(returns, execution_cost_rate, weights):
    increment = returns - execution_cost_rate
    losses = np.maximum(-increment, 0) @ weights
    full = increment @ weights
    return {'pretrade_envelope_ES99': risk.expected_shortfall(losses, .99),
            'pretrade_envelope_VaR99': risk.empirical_var(losses, .99),
            'mean_full_fill_net_return': float(full.mean()),
            'marked_risky_weight': float(weights.sum()), 'maximum_marked_weight': float(weights.max()),
            'nonzero_positions': int(sum(weights > 1e-9)), 'risky_sleeve_hhi': float(((weights / weights.sum()) ** 2).sum())}


def run():
    parent = load_json(core.CONFIG)['archived_case']
    basis = load_json(core.gate.replay.PROTOCOL)
    settings = load_json(ROOT / basis['s04_protocol'])
    rule = load_json(ROOT / basis['s06_protocol'])
    config = load_json(core.GATE_CONFIG)
    archive, _, orders, batch, price, names, law = core.read_batch(parent, settings, rule)
    cols = [names.index(key) for key, _, _ in batch]
    design, evaluation, digest = core.simulated_sets(law[:, cols], parent, config, load_json(core.gate.PROTOCOL))
    assert digest == orders['selection_draws_sha256']
    mark = np.array([float(price[key]) for key, _, _ in batch])
    qty = np.array([int(Decimal(q)) for _, q, _ in batch])
    limit = np.array([float(value) for _, _, value in batch])
    fee = config['fee_bps_per_trade_side'] / 10_000
    nav = float(orders['signal_nav_usd'])
    cash = float(orders['settled_cash_on_signal_usd']) / nav
    cost = limit * (1 + fee) / mark - 1
    assert (cost >= 0).all()
    control = np.floor(qty * .75) * mark / nav
    caps = np.minimum(qty * mark / nav, control.max())
    design_net = design - cost
    candidate, optimum = solve(np.maximum(-design_net, 0), design_net, 1 + cost, control, caps, cash)
    return {'protocol': file_info(PROTOCOL), 'source_protocol': file_info(core.CONFIG), 'archive': file_info(archive),
            'code': file_info(Path(__file__)), 'design_objective': optimum,
            'cases': {name: {'design': evaluate(design, cost, w), 'independent': evaluate(evaluation, cost, w)}
                      for name, w in (('uniform_control', control), ('cvar_continuous', candidate))},
            'candidate_marked_weights': {key: float(w) for (key, _, _), w in zip(batch, candidate, strict=True) if w > 1e-9}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    if args.check:
        assert result == load_json(RESULT)
    else:
        save_json(RESULT, result)
    print(result['cases'])


if __name__ == '__main__':
    main()
