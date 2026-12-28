"""Audit arbitrary partial executions in the fixed-position S09 terminal risk check."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from itertools import product
from pathlib import Path
import gzip
import json

import numpy as np

from tools.s08 import risk
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/algorithm_growth/partial_fills'
CONFIG = OUT / 'protocol.json'
GATE_CONFIG = ROOT / 'research/studies/path_allocation/protocol.json'


def loss(base, increment, nav, costs, fractions):
    return (base + increment @ fractions) / (nav - costs @ fractions)


def upper_envelope(base, increment, nav, costs):
    """Solve each linear-fractional worst loss with a positive denominator."""
    if nav <= costs.sum() or (costs < 0).any():
        raise ValueError('Transition losses must be nonnegative and leave positive NAV')
    lower = base / nav
    upper = np.maximum(0, base + np.maximum(increment, 0).sum(axis=1)) / (nav - costs.sum())
    for _ in range(54):
        mid = lower + (upper - lower) / 2
        residual = base - nav * mid + np.maximum(increment + mid[:, None] * costs, 0).sum(axis=1)
        lower = np.where(residual > 0, mid, lower)
        upper = np.where(residual > 0, upper, mid)
    fractions = increment + lower[:, None] * costs > 0
    realized = (base + (increment * fractions).sum(axis=1)) / (nav - fractions @ costs)
    np.testing.assert_allclose(upper, realized, rtol=1e-12, atol=1e-13)
    return np.maximum(upper, realized), fractions


def profile_stats(values, confidence, budget):
    return {'var': risk.empirical_var(values, confidence), 'es': risk.expected_shortfall(values, confidence),
            'paths_strictly_above_budget': int(np.sum(values > budget))}


def exhaustive(seed):
    rng = np.random.default_rng(seed)
    errors = []
    assessed = 0
    for case in range(24):
        count = case % 6 + 1
        returns = rng.uniform(-.65, 1.05, size=(23, count))
        starting_weights = rng.uniform(.04, .12, count)
        pos_changes = rng.uniform(-.03, .10, count)
        costs = rng.uniform(0, .004, count)
        base = -(returns @ starting_weights)
        increments = -returns * pos_changes
        actual, _ = upper_envelope(base, increments, 1., costs)
        masks = np.array(list(product((0, 1), repeat=count)), dtype=float).T
        brute = (base[:, None] + increments @ masks) / (1 - costs @ masks)
        errors.append(np.max(np.abs(actual - brute.max(axis=1))))
        fractions = rng.uniform(0, 1, (count, 12))
        selected = (base[:, None] + increments @ fractions) / (1 - costs @ fractions)
        assert (selected <= actual[:, None] + 1e-13).all()
        assessed += brute.size
    assert max(errors) < 1e-12
    return {'cases': len(errors), 'scenario_subset_pairs': assessed, 'largest_absolute_error': float(max(errors)),
            'tested_fractional_fills_per_case': 12}


def synthetic():
    returns = np.array([[-.5, .5]] * 2 + [[.5, -.5]] * 2 + [[0., 0.]] * 16)
    base = np.zeros(len(returns))
    increment = -.3 * returns
    costs = np.zeros(2)
    envelope, witness = upper_envelope(base, increment, 1., costs)
    exact_subset = {
        str(i) + str(j): loss(base, increment, 1., costs, np.array([i, j]))
        for i, j in product((0, 1), repeat=2)
    }
    assert {tuple(row) for row in witness} == {(True, False), (False, True), (False, False)}
    np.testing.assert_array_equal(exact_subset['11'], base)
    np.testing.assert_allclose(envelope, np.max(list(exact_subset.values()), axis=0), atol=1e-13)
    stats = {name: profile_stats(values, .95, .10) for name, values in exact_subset.items()}
    assert stats['11']['es'] == stats['00']['es'] == 0
    assert stats['01']['var'] == stats['10']['var'] == .15
    return {'fixed_subsets': stats, 'rowwise_envelope': profile_stats(envelope, .95, .10),
            'group_states_pass': True, 'arbitrary_subset_passes': False}


def terminal_paths(law, layout):
    """Reproduce the exact S06 terminal implied by synchronized block products."""
    starts = np.random.default_rng(layout['seed']).integers(0, len(law),
                                                           size=(layout['paths'], layout['blocks']))
    terminal_returns = np.expm1(np.log1p(law)[starts].sum(axis=1))
    return terminal_returns, starts


def simulated_sets(law, plan, config, gate_config):
    blocks = config['sessions_per_year'] // config['block_sessions']
    design, starts = terminal_paths(law, {'seed': gate_config['selection_seed'], 'blocks': blocks,
                                         'paths': config['selection_paths']})
    chunk = plan['evaluation_chunk_paths']
    eval_seed = gate_config['evaluation_seed']
    evaluation = np.concatenate([
        terminal_paths(law, {'seed': eval_seed + index, 'blocks': blocks,
                            'paths': min(chunk, config['evaluation_paths'] - row)})[0]
        for index, row in enumerate(range(0, config['evaluation_paths'], chunk))
    ])
    return design, evaluation, gate.ledger_hash(starts.tolist())


def read_batch(plan, settings, rule):
    archive = ROOT / plan['archive']
    body = json.loads(gzip.decompress(archive.read_bytes()))
    trace = body['pvh_cases'][plan['pvh_branch']]['methods'][plan['policy']]
    day, batch = next((day, orders) for day, orders in trace['orders_common'] if orders)
    assert day == plan['signal']
    decision = trace['decisions'][day]
    assert decision['after_trade']['execution_session'] == plan['execution']
    assert not decision['signal_positions'] and all(D(qty) > 0 for _, qty, _ in batch)
    source, windows = gate.shared_inputs(settings, rule, date.fromisoformat(plan['execution']))
    day = date.fromisoformat(day)
    names, history = windows[day]
    quotes = source[2][day].set_index('security_id').close_nominal_candidate_usd
    prices = {key: D(str(quotes.loc[key])) for key, _, _ in batch}
    return archive, trace, decision, batch, prices, names, gate.replay.blocks(history, rule, recent=False)


def archived_case(protocol, settings, rule, config, gate_config):
    plan = protocol['archived_case']
    profile = config['profiles'][plan['profile']]
    confidence, budget = profile['var_confidence'], profile['annual_loss_limit']
    archive, trace, decision, batch, prices, names, law = read_batch(plan, settings, rule)
    nav = D(decision['signal_nav_usd'])
    cash = D(decision['settled_cash_on_signal_usd'])
    fee = D(str(config['fee_bps_per_trade_side'])) / D(10000)
    marked = np.array([float(D(qty) * prices[key] / nav) for key, qty, _ in batch])
    adverse_costs = np.array([float(D(qty) * (D(limit) * (1 + fee) - prices[key]) / nav)
                              for key, qty, limit in batch])
    assert marked.sum() + adverse_costs.sum() <= float(cash / nav) + 1e-13
    observed_orders = {key: D(quantity) for session, key, quantity, _, _ in trace['fills_common']
                       if session == plan['execution']}
    observed_fractions = np.array([float(observed_orders.get(key, D(0)) / D(quantity))
                                   for key, quantity, _ in batch])
    assert ((0 <= observed_fractions) & (observed_fractions <= 1)).all()
    cols = [names.index(key) for key, _, _ in batch]
    design, evaluation, receipt = simulated_sets(law[:, cols], plan, config, gate_config)
    assert decision['selection_draws_sha256'] == receipt
    all_orders = np.ones(len(batch))
    no_orders = np.zeros(len(batch))
    rule_note = 'all buys from cash: all_fills=no_sales, no_fills=no_buys'

    def data(realizations):
        increment = -realizations * marked
        zero = np.zeros(len(realizations))
        envelope, witnesses = upper_envelope(zero, increment, 1., adverse_costs)
        return increment, zero, envelope, witnesses

    inc, zero, envelope, witnesses = data(design)
    shortlist = np.argsort(-envelope, kind='stable')[:4]
    candidate_es = [profile_stats(loss(zero, inc, 1., adverse_costs, witnesses[i]), confidence, budget)['es']
                    for i in shortlist]
    winner = int(shortlist[np.argmax(candidate_es)])
    witness = witnesses[winner].copy()

    def score(realizations, replay_stats):
        increments, base, upper, _ = data(realizations)
        subsets = {'all_fills': all_orders, 'no_fills': no_orders, 'archived_fractions_as_if_at_limits': observed_fractions,
                   'fixed_design_witness': witness}
        losses = {name: loss(base, increments, 1., adverse_costs, v) for name, v in subsets.items()}
        assert all((values <= upper + 1e-13).all() for values in losses.values())
        result = {name: profile_stats(values, confidence, budget) for name, values in losses.items()}
        result['rowwise_envelope'] = profile_stats(upper, confidence, budget)
        original = replay_stats['all_fills']
        np.testing.assert_allclose([result['all_fills']['var'], result['all_fills']['es']],
                                   [original['var'], original['expected_shortfall']], atol=1e-10, rtol=0.)
        return result

    return {'scenarios_design': len(design), 'scenarios_independent': len(evaluation),
            'lot_orders': len(batch), 'dated_roster_size': len(names),
            'actual_fills': len(observed_orders), 'matched_original_terminal_risk': True,
            'original_rule_groups': rule_note, 'adverse_cost_for_all_fills_nav_fraction': float(adverse_costs.sum()),
            'selection_paths_sha256': receipt, 'fixed_witness_design_path': winner,
            'fixed_witness_count': int(witness.sum()), 'archived_source': file_info(archive),
            'design': score(design, decision['submitted_design_states']),
            'independent': score(evaluation, decision['independent_candidate_before_fallback']),
            'actual_achieved_risk_from_archived_execution': decision['after_trade']['independent_risk'],
            'reported_risk_limit_fraction': budget}


def run():
    protocol = load_json(CONFIG)
    comparison = load_json(gate.replay.PROTOCOL)
    execution_path = ROOT / comparison['s04_protocol']
    block_path = ROOT / comparison['s06_protocol']
    return {'protocol': file_info(CONFIG), 'code': file_info(Path(__file__)),
            'reference_inputs': list(map(file_info, (GATE_CONFIG, gate.PROTOCOL, execution_path, block_path,
                                                     gate.released.MANIFEST, gate.released.ADMISSIONS))),
            'synthetic': synthetic(), 'exhaustive': exhaustive(20261124),
            'archived_case': archived_case(protocol, load_json(execution_path), load_json(block_path),
                                           load_json(GATE_CONFIG), load_json(gate.PROTOCOL))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    destination = OUT / 'result.json'
    if args.check:
        assert result == load_json(destination)
    else:
        save_json(destination, result)
    print(result['exhaustive'])
    print(result['archived_case']['independent'])


if __name__ == '__main__':
    main()
