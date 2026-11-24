"""Stress a published buy batch against the conservative terminal loss limit."""

from argparse import ArgumentParser
from decimal import Decimal as D
from pathlib import Path

import numpy as np

from tools.s08 import risk
from tools.s09 import partial_fill_envelope as core
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


PROTOCOL = core.OUT / 'strict_sensitivity_protocol.json'
DESTINATION = core.OUT / 'strict_sensitivity.json'


def run():
    study = load_json(PROTOCOL)
    reference = load_json(core.OUT / study['order_batch_protocol'])
    plan = reference['archived_case']
    comparison = load_json(core.gate.replay.PROTOCOL)
    config = load_json(core.GATE_CONFIG)
    gate_config = load_json(core.gate.PROTOCOL)
    profile = config['profiles'][study['profile']]
    loss_limit = profile['annual_loss_limit']
    alpha = profile['var_confidence']
    archive, _, decision, batch, prices, names, law = core.read_batch(
        plan, load_json(ROOT / comparison['s04_protocol']), load_json(ROOT / comparison['s06_protocol']),
    )
    columns = [names.index(key) for key, _, _ in batch]
    design, evaluation, digest = core.simulated_sets(law[:, columns], plan, config, gate_config)
    assert digest == decision['selection_draws_sha256']
    nav = D(decision['signal_nav_usd'])
    fee = D(str(config['fee_bps_per_trade_side'])) / D(10000)

    def score(trajectories, increments, costs):
        increments = -trajectories * increments
        zero = np.zeros(len(trajectories))
        envelope, _ = core.upper_envelope(zero, increments, 1., costs)
        filled = core.loss(zero, increments, 1., costs, np.ones(len(costs)))
        assert (filled <= envelope + 1e-13).all()
        return {'all_fills': core.profile_stats(filled, alpha, loss_limit),
                'envelope': {**core.profile_stats(envelope, alpha, loss_limit),
                             'var_upper_one_sided95': risk.quantile_bounds(envelope, alpha, .95).upper_one_sided}}

    results = {}
    for fraction in study['quantity_caps']:
        quantities = [int(D(qty) * D(fraction)) for _, qty, _ in batch]
        increments = np.array([float(qty * prices[key] / nav) for qty, (key, _, _) in zip(quantities, batch, strict=True)])
        costs = np.array([float(qty * (D(limit) * (1 + fee) - prices[key]) / nav)
                          for qty, (key, _, limit) in zip(quantities, batch, strict=True)])
        a, b = score(design, increments, costs), score(evaluation, increments, costs)
        results[fraction] = {'nonzero_orders': sum(qty > 0 for qty in quantities),
                             'marked_risky_nav_fraction_before_fees': float(increments.sum()),
                             'design': a, 'independent': b,
                             'passes_conditional_terminal_criterion': max(
                                 a['envelope']['es'], b['envelope']['es'], b['envelope']['var_upper_one_sided95'],
                             ) <= loss_limit}
    envelopes = [row['independent']['envelope']['es'] for row in results.values()]
    assert all(a >= b for a, b in zip(envelopes, envelopes[1:]))
    return {'protocol': file_info(PROTOCOL), 'case_protocol': file_info(core.CONFIG), 'data': file_info(archive),
            'code': file_info(Path(__file__)), 'risk_code': file_info(Path(core.__file__)),
            'profile': study['profile'], 'tail_probability': alpha, 'model_terminal_loss_limit': loss_limit,
            'path_counts': {'design': len(design), 'independent': len(evaluation)},
            'results_by_quantity_cap': results}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    if args.check:
        assert load_json(DESTINATION) == result
    else:
        save_json(DESTINATION, result)
    for name, row in result['results_by_quantity_cap'].items():
        print(name, row['nonzero_orders'], row['independent']['envelope'], row['passes_conditional_terminal_criterion'])


if __name__ == '__main__':
    main()
