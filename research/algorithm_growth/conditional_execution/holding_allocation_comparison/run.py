"""Сравнить три распределения риска на одном архивном пакете."""

from argparse import ArgumentParser
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import allocate
from tools.s09 import growth_preflight_fills as fills
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '7e83aff55cb259f310502678f556862ce2f67e131c9e81bb3fd4ad96bc98ee27'


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def portfolio_metrics(quantities, marks, cost, nav, paths, alpha, limit):
    scores = fills.outcomes(paths, quantities, marks, cost, nav, alpha, limit)
    weights = np.array([float(q * mark / nav) for q, mark in zip(quantities, marks, strict=True)])
    transition_cost = sum(q * c for q, c in zip(quantities, cost, strict=True))
    end_nav = 1 - float(transition_cost / nav) + paths @ weights
    assert np.isfinite(end_nav).all() and (end_nav > 0).all()
    scores['risky_sleeve_hhi'] = float((weights / weights.sum()) @ (weights / weights.sum()))
    scores['largest_name_nav_fraction'] = float(weights.max())
    return scores, np.log(end_nav)


def run():
    protocol_file = HERE / 'protocol.json'
    assert sha(protocol_file) == PROTOCOL_SHA256
    protocol = json.loads(protocol_file.read_bytes())
    h26 = HERE.parents[1] / 'preflight/fills/result.json'
    assert sha(h26) == protocol['source_result_sha256']
    plan = json.loads(core.CONFIG.read_bytes())['archived_case']
    release = json.loads(core.gate.replay.PROTOCOL.read_bytes())
    settings = json.loads((core.ROOT / release['s04_protocol']).read_bytes())
    rule = json.loads((core.ROOT / release['s06_protocol']).read_bytes())
    config = json.loads(core.GATE_CONFIG.read_bytes())
    seeds = json.loads(core.gate.PROTOCOL.read_bytes())
    assert plan['signal'] == protocol['signal'] and plan['execution'] == protocol['execution']
    assert (config['selection_paths'], config['evaluation_paths']) == (768, 4096)
    archive, _, decision, orders, marks_by_id, names, law = core.read_batch(plan, settings, rule)
    assert sha(archive) == protocol['source_archive_sha256']
    ids = [key for key, _, _ in orders]
    caps = [int(D(qty)) for _, qty, _ in orders]
    baseline = [qty * 3 // 4 for qty in caps]
    baseline_hash = sha256(json.dumps({key: q for key, q in zip(ids, baseline) if q},
                                      sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert baseline_hash == protocol['baseline_positive_lots_sha256']
    nav = D(decision['signal_nav_usd'])
    cash = D(decision['settled_cash_on_signal_usd'])
    assert nav == cash == D(protocol['starting_nav_and_settled_cash_usd'])
    fee = D(str(config['fee_bps_per_trade_side'])) / 10000
    marks = [marks_by_id[key] for key in ids]
    pay = [D(limit) * (1 + fee) for _, _, limit in orders]
    cost = [payment - mark for payment, mark in zip(pay, marks, strict=True)]
    budget = D(protocol['marked_budget_usd'])
    assert sum(q * mark for q, mark in zip(baseline, marks, strict=True)) == budget
    risk_law = law[:, [names.index(key) for key in ids]]
    covariance = np.cov(risk_law, rowvar=False, ddof=1)
    allocation = allocate(covariance, ids, marks, caps, baseline)
    fitting = {name: allocation[name] for name in ('sample_covariance', 'shrunk_covariance')}
    portfolios = {'uniform': baseline, **{name: fit['lots'] for name, fit in fitting.items()}}
    purchase_receipt = {}
    for name, lots in portfolios.items():
        marked = sum(int(q) * mark for q, mark in zip(lots, marks, strict=True))
        required = sum(int(q) * payment for q, payment in zip(lots, pay, strict=True))
        assert all(0 <= q <= allocation['lot_caps'][key] for key, q in zip(ids, lots, strict=True))
        if not (0 <= budget - marked <= budget * D(str(protocol['relative_marked_budget_tolerance'])) and required <= cash):
            raise ValueError(f'Пакет вне допуска по общему номиналу или кассе: {name}')
        purchase_receipt[name] = {
            'orders': [[key, int(qty), limit] for (key, _, limit), qty in zip(orders, lots, strict=True) if qty],
            'marked_notional_usd': str(marked),
            'distance_from_target_usd': str(budget - marked),
            'required_cash_usd': str(required),
            'purchase_fee_usd': str(required * fee / (1 + fee)),
        }

    fresh_seeds = {**seeds, 'evaluation_seed': seeds['evaluation_seed'] + protocol['evaluation_seed_offset']}
    _, paths, selection_digest = core.simulated_sets(risk_law, plan, config, fresh_seeds)
    assert selection_digest == decision['selection_draws_sha256']
    outcomes, logs, normalized, normalized_logs = {}, {}, {}, {}
    for name, lots in portfolios.items():
        lots = [int(qty) for qty in lots]
        outcomes[name], logs[name] = portfolio_metrics(lots, marks, cost, nav, paths, .99, .10)
        marked = D(purchase_receipt[name]['marked_notional_usd'])
        normalized[name], normalized_logs[name] = portfolio_metrics(
            [D(qty) * budget / marked for qty in lots], marks, cost, nav, paths, .99, .10,
        )

    candidate = 'shrunk_covariance'
    contrasts = {}
    for comparator in ('uniform', 'sample_covariance'):
        contrasts[comparator] = {
            'different_lots': purchase_receipt[candidate]['orders'] != purchase_receipt[comparator]['orders'],
            'es99_reduction': outcomes[comparator]['envelope_post']['es'] - outcomes[candidate]['envelope_post']['es'],
            'paired_expected_log_delta': float((logs[candidate] - logs[comparator]).mean()),
            'es99_reduction_normalized': normalized[comparator]['envelope_post']['es'] - normalized[candidate]['envelope_post']['es'],
            'paired_expected_log_delta_normalized': float((normalized_logs[candidate] - normalized_logs[comparator]).mean()),
        }
    count = outcomes[candidate]['envelope_post']['paths_strictly_above_budget']
    return {
        'protocol_sha256': PROTOCOL_SHA256,
        'source_result_sha256': sha(h26),
        'original_selection_starts_sha256': selection_digest,
        'evaluation_seed': fresh_seeds['evaluation_seed'],
        'evaluation_paths': len(paths),
        'candidate_orders': purchase_receipt,
        'common_lot_caps': allocation['lot_caps'],
        'optimization': {name: {key: value for key, value in fit.items() if key != 'lots'} for name, fit in fitting.items()},
        'evaluation': outcomes,
        'paired_contrasts': contrasts,
        'risk_comparison_admitted': count <= len(paths) // 100 and all(
            cmp['different_lots'] and cmp['es99_reduction'] > 0 and cmp['paired_expected_log_delta'] >= 0
            and cmp['es99_reduction_normalized'] > 0 and cmp['paired_expected_log_delta_normalized'] >= 0
            for cmp in contrasts.values()
        ),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run()
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False, default=str) + '\n').encode()
    if args.check:
        assert args.output.read_bytes() == body
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
