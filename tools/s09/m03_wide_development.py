"""Continue the wide M03 ledger through documented event branches."""

from argparse import ArgumentParser
from contextlib import nullcontext
from datetime import date
from decimal import localcontext
from functools import lru_cache
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import wide_2020_q1_actions as actions
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m03_wide_development'
PROTOCOL = OUT / 'protocol.json'
METHODS = (*gate.METHODS, 'markowitz_quarterly')


def active_independent_assess(names, history, law, covariance, states, profile, config, seed):
    """Project the same draws on the union of nonzero positions only."""
    block, days = config['block_sessions'], config['sessions_per_year']
    count, chunk = config['evaluation_paths'], 256
    weights = {label: gate.array_weights(names, row['weights']) for label, row in states.items()}
    modeled = {label: x for label, x in weights.items() if x is not None and x.any()}
    results = {}
    if modeled:
        matrix = np.column_stack(list(modeled.values()))
        live = matrix.any(axis=1)
        changes = []
        for index, left in enumerate(range(0, count, chunk)):
            sample, _ = gate.replay.s06_paths.path_factors(history[:, live], law[:, live], block, days // block,
                                                          min(chunk, count - left), seed + index)
            sample -= 1.
            changes.append(sample @ matrix[live])
        paths = np.concatenate(changes)
        for index, (label, vector) in enumerate(modeled.items()):
            results[label] = gate.risk_stats(paths[:, :, index], vector, covariance, profile)
    flat = np.zeros((count, days))
    for label, vector in weights.items():
        if vector is None:
            results[label] = {'missing_held_history': sorted(states[label]['weights'].keys() - set(names))}
        elif not vector.any():
            results[label] = gate.risk_stats(flat, vector, covariance, profile)
    return results


def optimize_check(path, profile):
    """Verify the projection against the original full-universe implementation."""
    rng = np.random.default_rng(240111)
    history = np.exp(np.cumsum(rng.normal(0, .01, (253, 11)), axis=0))
    law = history[21:] / history[:-21] - 1
    covariance = np.cov(law, rowvar=False, ddof=0) * 12
    names = tuple(str(i) for i in range(history.shape[1]))
    states = {'active': {'weights': {'1': .12, '4': .03}}, 'cash': {'weights': {}},
              'unknown': {'weights': {'new': .03}}, 'other': {'weights': {'8': .4}}}
    reduced = {**path, 'evaluation_paths': 512}
    reference = gate.independent_assess(names, history, law, covariance, states, profile, reduced, 819)
    actual = active_independent_assess(names, history, law, covariance, states, profile, reduced, 819)
    assert reference.keys() == actual.keys()
    for label, values in reference.items():
        assert values.keys() == actual[label].keys()
        for key, value in values.items():
            if isinstance(value, list):
                assert value == actual[label][key]
            else:
                np.testing.assert_allclose(actual[label][key], value, rtol=1e-11, atol=1e-12)
    return {'states_compared': len(states), 'draws': reduced['evaluation_paths']}


def schedule_hook(profile, config, signals, cache):
    original = gate.choose_orders

    def choose(context, _, __, method, held, prices, nav, cash, fee, band, grid, seed):
        day = signals[seed]
        source = 'markowitz' if method == 'markowitz_quarterly' else method
        key = (day, method, tuple(sorted(held.items())), nav, cash, fee, band)
        if key in cache:
            weights, orders, audit = cache[key]
            return weights, orders, dict(audit)
        if method == 'markowitz_quarterly' and day.month not in (3, 6, 9, 12):
            names, history, law, covariance, _, design, digest = context
            states = gate.projected(held, prices, nav, cash, [], fee)
            state = {'current': states['no_fills']}
            current = gate.assess(design, names, covariance, state, profile)['current']
            if 'missing_held_history' not in current and gate.admissible(current, profile, config, independent=False):
                validation = active_independent_assess(names, history, law, covariance, state, profile, config, seed)['current']
                if gate.admissible(validation, profile, config, independent=True):
                    # Recovering exact hold quantities from ratios can be one share short
                    # at a Decimal boundary. Use the established independent verifier's
                    # explicit no-order convention instead of recomputing a target.
                    weights, orders = None, []
                    audit = {
                        'status': 'quarterly_hold_passed_both_checks', 'submitted_fraction': 0.,
                        'selection_draws_sha256': digest, 'before_trade_risk': current,
                        'signal_positions': {name: str(qty) for name, qty in sorted(held.items())},
                        'settled_cash_on_signal_usd': str(cash), 'signal_nav_usd': str(nav),
                        'independent_candidate_before_fallback': {'current': validation},
                    }
                    cache[key] = weights, orders, audit
                    return weights, orders, dict(audit)
        weights, orders, audit = original(context, profile, config, source, held, prices, nav, cash, fee, band,
                                          grid, seed)
        if method == 'markowitz_quarterly' and day.month not in (3, 6, 9, 12):
            audit['quarterly_risk_override'] = True
        cache[key] = weights, orders, audit
        return weights, orders, dict(audit)
    return choose


def evaluate(tape, settings, make_design, validation_seed, grid, config, profile, end):
    runs = {}
    restriction = end
    for method in METHODS:
        candidate, account = gate.through(tape, settings, restriction)
        runs[method] = gate.ledger_case(method, candidate, account, make_design, validation_seed, grid, config, profile)
        stop = runs[method][0][0]['unknown']
        if method in gate.METHODS and stop:
            restriction = min(restriction, date.fromisoformat(stop['day']))
        print(method, runs[method][0][0]['last_completed_session'], stop and (stop['key'], stop['reason']), flush=True)
    common = sorted(set.intersection(*(set(row['date'] for row in runs[method][2]) for method in gate.METHODS)))
    ablation = sorted({row['date'] for row in runs['markowitz_quarterly'][2]} & set(common))
    assert common == [day for day in tape[3] if day <= common[-1]]
    assert ablation == common[:len(ablation)]
    return runs, common, ablation


def compact_case(run, common):
    trace, accounting, daily, decisions = run
    summary_decisions = {day: (weights or {}, audit) for day, (weights, audit) in decisions.items()}
    result = gate.summarize_case((trace, accounting, daily, summary_decisions), common)
    result['daily_common'] = [{key: str(value) if isinstance(value, gate.D) or isinstance(value, date) else value
                              for key, value in row.items()} for row in daily if row['date'] in common]
    result['orders_common'] = [(str(day), [(key, str(units), str(price)) for key, units, price in orders])
                               for day, _, orders in trace[1] if day in common]
    result['fills_common'] = [(str(day), key, str(units), str(price), str(fee))
                             for day, key, units, price, fee in trace[2] if day in common]
    return result


def run():
    protocol = load_json(PROTOCOL)
    gate_protocol = load_json(gate.PROTOCOL)
    plan = load_json(gate.replay.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    config = load_json(ROOT / plan['path_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    profile = config['profiles'][protocol['profile']]
    end = date.fromisoformat(protocol['end'])
    tape, windows = gate.shared_inputs(settings, rule, end)
    ftv_tape, ftv_evidence = gate.fortive_inputs(tape)
    scenarios = {str(day): actions.apply(ftv_tape, day, through_september=True)
                 for day in actions.PVH_EX_DATES}
    ordinal = {day: index for index, day in enumerate(windows)}
    seeds = {day: gate_protocol['evaluation_seed'] + 100 * index for day, index in ordinal.items()}
    subspace_check = optimize_check(config, profile)
    outcomes, traces = {}, {}
    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as workspace:
        money.prec = 40
        memo = {}

        @lru_cache(maxsize=2)
        def make_design(day):
            if day not in memo:
                names, history, law, covariance, weights, factors, digest = gate.design_for(
                    windows[day], rule, config, gate_protocol['selection_seed'] + ordinal[day],
                )
                path = Path(workspace) / f'{day}.npy'
                np.save(path, factors)
                memo[day] = (names, history, law, covariance, weights, path, digest)
            names, history, law, covariance, weights, path, digest = memo[day]
            return names, history, law, covariance, weights, np.load(path, mmap_mode='r'), digest

        select = schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
        with patch.object(gate, 'choose_orders', select), patch.object(gate, 'independent_assess', active_independent_assess):
            for label, (market, evidence) in scenarios.items():
                print('PVH', label, flush=True)
                runs, common, ablation = evaluate(market, settings, make_design, seeds.__getitem__,
                                                  gate_protocol['grid'], config, profile, end)
                traces[label] = runs
                outcomes[label] = {'actions': evidence, 'first_session': str(common[0]),
                                   'common_marks': len(common), 'last_common_session': str(common[-1]),
                                   'complete': common[-1] == end, 'ablation_marks': len(ablation),
                                   'methods': {m: compact_case(r, common if m in gate.METHODS else ablation)
                                               for m, r in runs.items()}}

    lhs, rhs = traces.values()
    cutoff = min(actions.PVH_EX_DATES)
    for method in METHODS:
        for index in (1, 2, 3):
            assert [row for row in lhs[method][0][index] if row[0] < cutoff] == [
                row for row in rhs[method][0][index] if row[0] < cutoff]
    stock_inputs, stock_code = gate.replay.joint.stage_receipts(tape[-1])
    prior = load_json(gate.OUT)
    all_files = {row['path']: row for row in
                 [*stock_inputs, *stock_code, *prior['inputs'], *prior['code'],
                  *map(file_info, (PROTOCOL, Path(__file__), Path(actions.__file__),
                                   gate.OUT))]}
    return {'protocol': protocol['id'], 'scope': protocol['scope'], 'profile': protocol['profile'],
            'first_session': str(gate.ORIGIN), 'end_requested': str(end),
            'roster_by_signal': {str(day): len(window[0]) for day, window in windows.items()},
            'active_subspace_check': subspace_check, 'pvh_prefix_unchanged': True,
            'ftv_evidence': ftv_evidence, 'pvh_cases': outcomes, 'receipts': list(all_files.values())}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = run()
    result = json.dumps(payload, indent=2, allow_nan=False, ensure_ascii=False) + '\n'
    report = payload.copy()
    report['pvh_cases'] = {name: {
        **{key: value for key, value in case.items() if key != 'methods'},
        'methods': {method: {key: value for key, value in row.items()
                             if key not in {'daily_common', 'orders_common', 'fills_common', 'decisions'}}
                    for method, row in case['methods'].items()},
    } for name, case in payload['pvh_cases'].items()}
    report['full_result'] = 'result.json.gz'
    summary = json.dumps(report, indent=2, allow_nan=False, ensure_ascii=False) + '\n'
    if args.check:
        assert gzip.decompress((OUT / 'result.json.gz').read_bytes()) == result.encode()
        assert (OUT / 'summary.json').read_text() == summary
    else:
        (OUT / 'result.json.gz').write_bytes(gzip.compress(result.encode(), mtime=0))
        (OUT / 'summary.json').write_text(summary)


if __name__ == '__main__':
    main()
