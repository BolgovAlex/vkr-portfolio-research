"""Screen partial-fill limits and frozen versus adaptive books on archived S09."""

from argparse import ArgumentParser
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

from tools.s09 import m05_moving_roster_stress as moved
from tools.s09 import partial_fill_envelope as fill
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/algorithm_growth/preflight/policies'
PROTOCOL = OUT / 'protocol.json'
gate = moved.gate
D = gate.D


def draw_sets(law, config, gate_config, index):
    blocks = config['sessions_per_year'] // config['block_sessions']
    design, starts = fill.terminal_paths(law, {
        'seed': gate_config['selection_seed'] + index, 'paths': config['selection_paths'], 'blocks': blocks,
    })
    independent = np.concatenate([
        fill.terminal_paths(law, {'seed': gate_config['evaluation_seed'] + 100 * index + offset,
                                 'paths': min(256, config['evaluation_paths'] - left), 'blocks': blocks})[0]
        for offset, left in enumerate(range(0, config['evaluation_paths'], 256))
    ])
    return design, independent, gate.ledger_hash(starts.tolist())


def scenario_losses(returns, incoming, columns, quantities, cost):
    base = -returns @ incoming
    marginal = -returns[:, columns] * quantities
    upper, choices = fill.upper_envelope(base, marginal, 1., cost)
    n = len(quantities)
    patterns = {'all_fills': np.ones(n), 'no_sales': quantities > 0, 'no_buys': quantities < 0,
                'no_fills': np.zeros(n)}
    by_group = {key: fill.loss(base, marginal, 1., cost, state) for key, state in patterns.items()}
    group_max = np.max(list(by_group.values()), axis=0)
    assert (group_max <= upper + 2e-13).all()
    return base, marginal, upper, choices, by_group, group_max


def stats(losses, profile):
    confidence, limit = profile['var_confidence'], profile['annual_loss_limit']
    result = fill.profile_stats(losses, confidence, limit)
    upper = gate.replay.risk.quantile_bounds(losses, confidence, .95).upper_one_sided
    result['upper_var_95'] = upper
    result['terminal_pass'] = result['es'] <= limit and upper <= limit
    return result


def archive_prices(tape, day, held):
    frame = tape[2][day].set_index('security_id')
    price = {key: D(str(v)) for key, v in frame.close_nominal_candidate_usd.items() if pd.notna(v)}
    for key in held:
        point = pd.Timestamp(day), key
        if point in tape[0].index:
            candidate = tape[0].at[point, moved.year_end.MARK]
            if pd.notna(candidate):
                price[key] = D(str(candidate))
    return price


def scan(tape, windows, methods, cases, rule, config, gate_config):
    results = []
    for index, (day, (names, history)) in enumerate(windows.items()):
        label = day.isoformat()
        law = gate.replay.blocks(history, rule, recent=False)
        for method in methods:
            archive = cases[method]
            decision = archive['decisions'][label]
            batch = dict(archive['orders_common']).get(label, [])
            row = {'day': label, 'method': method, 'gate_status': decision['status'], 'orders': len(batch)}
            if not batch:
                results.append({**row, 'status': 'empty'})
                continue
            held = {k: D(v) for k, v in decision['signal_positions'].items()}
            prices = archive_prices(tape, day, held)
            members = held.keys() | {key for key, _, _ in batch}
            missing_law, missing_price = sorted(members - set(names)), sorted(members - prices.keys())
            if missing_law or missing_price:
                results.append({**row, 'status': 'unsupported', 'missing_law': missing_law, 'missing_marks': missing_price})
                continue
            keys = tuple(key for key in names if key in members)
            nav = D(decision['signal_nav_usd'])
            fee = D(config['fee_bps_per_trade_side']) / 10000
            columns = [keys.index(key) for key, _, _ in batch]
            signed = np.array([float(D(qty) * prices[key] / nav) for key, qty, _ in batch])
            costs = np.array([float((D(qty) * (D(limit) - prices[key]) + abs(D(qty)) * D(limit) * fee) / nav)
                              for key, qty, limit in batch])
            assert (costs >= 0).all() and sum(costs) < 1
            incoming = np.array([float(held.get(key, D(0)) * prices[key] / nav) for key in keys])
            design, evaluation, digest = draw_sets(law[:, [names.index(k) for k in keys]], config, gate_config, index)
            assert digest == decision['selection_draws_sha256']
            base, delta, upper, choices, corner, _ = scenario_losses(design, incoming, columns, signed, costs)
            for name, loss in corner.items():
                archived = decision['submitted_design_states'][name]
                current = stats(loss, config['profiles']['moderate'])
                np.testing.assert_allclose([current['var'], current['es']],
                                           [archived['var'], archived['expected_shortfall']], rtol=0, atol=2e-10)
            base_eval, delta_eval, upper_eval, _, eval_corner, group = scenario_losses(evaluation, incoming, columns, signed, costs)
            assert all(np.isfinite(x).all() for x in (base_eval, upper_eval, group))
            both = {}
            for name, profile in config['profiles'].items():
                worst = np.argsort(-upper, kind='stable')[:4]
                score = [stats(fill.loss(base, delta, 1., costs, choices[i]), profile)['es'] for i in worst]
                winner = int(worst[np.argmax(score)])
                witness = fill.loss(base_eval, delta_eval, 1., costs, choices[winner])
                assert (witness <= upper_eval + 2e-13).all()
                both[name] = {'corners': {k: stats(v, profile) for k, v in eval_corner.items()},
                              'group_max': stats(group, profile), 'envelope': stats(upper_eval, profile),
                              'fixed_subset': stats(witness, profile), 'subset_size': int(choices[winner].sum()),
                              'fixed_subset_orders': [entry for entry, selected in zip(batch, choices[winner], strict=True)
                                                      if selected]}
            results.append({**row, 'status': 'scored', 'sets': both})
    return results


def compare_frozen(tape, rights, windows, settings, source, methods, rule, config, gate_config):
    start, end = min(windows), max(tape[3])
    native_choose = gate.choose_orders
    calendar = list(map(str, tape[3]))
    profiles = config['profiles']['moderate']
    indexes = {day: i for i, day in enumerate(windows)}
    earliest_seed = gate_config['evaluation_seed']
    seed = lambda day: earliest_seed + 100 * indexes[day]

    def choose(context, profile, options, method, held, prices, nav, cash, fee, band, grid, evaluation_seed):
        if evaluation_seed == earliest_seed:
            return native_choose(context, profile, options, method, held, prices, nav, cash, fee, band, grid, evaluation_seed)
        # The reconciliation callback needs the actual signal book and the explicit no-order convention.
        return None, [], {'signal_positions': {k: str(v) for k, v in held.items()},
                          'signal_nav_usd': str(nav), 'settled_cash_on_signal_usd': str(cash)}

    with TemporaryDirectory() as folder:
        registry = {}

        @lru_cache(maxsize=2)
        def design_at(day):
            if day not in registry:
                names, prices, law, cov, targets, factors, digest = gate.design_for(
                    windows[day], rule, config, gate_config['selection_seed'] + indexes[day])
                path = Path(folder) / f'{day}.npy'
                np.save(path, factors)
                registry[day] = names, prices, law, cov, targets, path, digest
            names, prices, law, cov, targets, path, digest = registry[day]
            return names, prices, law, cov, targets, np.load(path, mmap_mode='r'), digest

        result = {}
        with rights.adapt(), patch.object(gate, 'choose_orders', choose), patch.object(
            gate, 'independent_assess', moved.development.active_independent_assess,
        ):
            for method in methods:
                restricted, cfg = gate.through(tape, settings, end)
                book = gate.ledger_case(method, restricted, cfg, design_at, seed, gate_config['grid'], config, profiles)
                assert D(book[1]['maximum_nav_error_usd']) == 0
                original = source[method]
                trace = book[0]
                daily = book[2]
                assert [str(x['date']) for x in daily] == calendar[:len(daily)]
                assert str(trace[1][0][0]) == str(start)
                assert [[key, str(q), str(p)] for key, q, p in trace[1][0][2]] == dict(original['orders_common'])[str(start)]
                first_execution = original['decisions'][str(start)]['after_trade']['execution_session']
                expected_first = [row for row in original['fills_common'] if row[0] == first_execution]
                assert [[str(day), key, str(qty), str(price), str(fee)] for day, key, qty, price, fee in trace[2]] == expected_first
                stop = trace[0]['unknown']
                last = str(daily[-1]['date'])
                adaptive = [x for x in original['daily_common'] if x['date'] <= last]
                assert len(adaptive) == len(daily)
                assert all(x['nav_usd'] == D(y['nav_usd']) for x, y in zip(daily, adaptive, strict=True)
                           if str(x['date']) <= first_execution)
                fixed_nav, live_nav = daily[-1]['nav_usd'], D(adaptive[-1]['nav_usd'])
                result[method] = {'origin': str(start), 'last_common_mark': last, 'marks': len(daily),
                                  'complete_year': stop is None and len(daily) == 253, 'fixed_first_stop': stop,
                                  'initial_fills': len(expected_first), 'exact_initial_execution': True,
                                  'fixed_nav_usd': str(fixed_nav), 'adaptive_nav_usd': str(live_nav),
                                  'adaptive_minus_fixed_nav_usd': str(live_nav - fixed_nav),
                                  'fixed_drawdown': str(max(D(x['drawdown']) for x in daily)),
                                  'adaptive_drawdown': str(max(D(x['drawdown']) for x in adaptive)),
                                  'fixed_independent_nav_error': book[1]['maximum_nav_error_usd']}
                print(method, 'freeze', last, stop, flush=True)
    return result


def run(section):
    plan = load_json(PROTOCOL)
    frozen = load_json(moved.PROTOCOL)
    settings, config, rule, gate_config = moved.annual.execution_settings(frozen)
    pvh = frozen['pvh_branches'][0]
    dates = moved.annual.exchange_dates(date.fromisoformat(frozen['origin']), frozen['horizon'], 0)
    raw, windows = gate.shared_inputs(settings, rule, dates[-1])
    corrected, _ = gate.fortive_inputs(raw)
    corrected, _ = moved.m03_rollins.overlay(moved.development.actions.apply)(
        corrected, date.fromisoformat(pvh), through_september=True)
    tape, rights, _ = moved.year_end.extend(corrected)
    cases = json.loads(gzip.decompress(moved.year_end.OUT.read_bytes()))['pvh_cases'][pvh]['methods']
    methods = plan[section]['methods']
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        if section == 'h25':
            data = scan(tape, windows, methods, cases, rule, config, gate_config)
        else:
            data = compare_frozen(tape, rights, windows, settings, cases, methods, rule, config, gate_config)
    return {'hypothesis': section, 'data': data,
            'receipts': [file_info(p) for p in (PROTOCOL, Path(__file__), moved.PROTOCOL, moved.year_end.OUT,
                                               fill.GATE_CONFIG, gate.PROTOCOL, gate.released.MANIFEST)]}


def main():
    arg = ArgumentParser(description=__doc__)
    arg.add_argument('--section', choices=['h25', 'h30'], required=True)
    arg.add_argument('--check', action='store_true')
    args = arg.parse_args()
    result = run(args.section)
    path = OUT / f'{args.section}.json'
    if args.check:
        assert result == load_json(path)
    else:
        save_json(path, result)
    print(args.section, len(result['data']), flush=True)


if __name__ == '__main__':
    main()
