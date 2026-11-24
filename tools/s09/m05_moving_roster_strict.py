"""Run the frozen M05 Apple Close shock under the conservative fixed-target gate."""

from argparse import ArgumentParser
from collections import Counter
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

from tools.s09 import m05_moving_roster_stress as original
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m05_moving_roster_strict'
PROTOCOL = OUT / 'protocol.json'
gate = original.gate
D = gate.D


def summarize(trace, calendar, initial, windows):
    observed = [row['date'] for row in trace['daily_common']]
    assert observed and observed == calendar[:len(observed)]
    decisions = trace['decisions']
    statuses = Counter(row['status'] for row in decisions.values())
    complete = observed == calendar and trace['stop'] is None
    marked = {day: row for day, row in decisions.items() if 'after_trade' in row}
    measurement = original.measure({**trace, 'decisions': marked}, initial, windows)
    if not complete:
        measurement['terminal_loss_usd'] = None
        measurement['last_observed_nav_usd'] = measurement.pop('terminal_nav_usd')
    return {
        **measurement,
        'complete': complete,
        'stop': trace['stop'],
        'refusals': trace['execution_refusals_full_trace'],
        'reconciled': trace['accounting_full_own_trace'],
        'signal_gate_statuses': dict(sorted(statuses.items())),
        'after_trade_fixed_target_failed_dates': sorted(day for day, row in marked.items()
                                                        if not row['after_trade']['fixed_target_passed']),
    }


def shock_day_evidence(trace, shock):
    signal, closing, key = (shock[field] for field in ('signal', 'execution', 'security_id'))
    orders, fills = original.order_and_fill(trace)
    decision = trace['decisions'].get(signal, {})
    daily = {row['date']: row for row in trace['daily_common']}
    after = decision.get('after_trade', {})
    return {
        'signal_position': decision.get('signal_positions', {}).get(key, '0') if decision else None,
        'submitted_order': orders.get(signal, {}).get(key),
        'fill': fills.get(closing, {}).get(key),
        'closing_position': after.get('positions', {}).get(key, '0') if after else None,
        'closing_nav_usd': daily[closing]['nav_usd'] if closing in daily else None,
    }


def compare(control, stress, calendar, initial, windows, shock):
    quote_date = shock['execution']
    common = min(len(control['daily_common']), len(stress['daily_common']))
    before_shock = [day for day in calendar[:common] if day < quote_date]
    assert before_shock
    original.exact_prefix(control, stress, quote_date)
    before_order = {day: row for day, row in control['decisions'].items() if day < quote_date}
    after_order = {day: row for day, row in stress['decisions'].items() if day < quote_date}
    # Achieved risk at the scheduled execution uses the (possibly changed) close.
    strip_execution = lambda decisions: {
        day: {field: value for field, value in row.items() if field != 'after_trade'}
        for day, row in decisions.items()
    }
    assert strip_execution(before_order) == strip_execution(after_order)
    histories = {name: summarize(trace, calendar, initial, windows)
                 for name, trace in (('control', control), ('stress', stress))}
    ends = [histories[name]['terminal_loss_usd'] for name in ('control', 'stress')]
    return {
        **histories,
        'identical_pre_shock_marks_orders_fills_and_signal_decisions': True,
        'common_marks': common,
        'common_last_mark': calendar[common - 1],
        'shock_day': {name: shock_day_evidence(trace, shock)
                      for name, trace in (('control', control), ('stress', stress))},
        'terminal_loss_delta_usd': None if None in ends else str(D(ends[1]) - D(ends[0])),
    }


def run():
    plan = load_json(PROTOCOL)
    frozen = load_json(ROOT / plan['frozen_shock_protocol'])
    settings, config, rule, gate_config = original.annual.execution_settings(frozen)
    profile = config['profiles'][plan['profile']]
    assert (profile['var_confidence'], profile['annual_loss_limit']) == (.99, .10)
    assert plan['pvh_branch'] == frozen['pvh_branches'][0]
    dates = original.annual.exchange_dates(date.fromisoformat(frozen['origin']), frozen['horizon'], 0)
    calendar = list(map(str, dates))
    raw, windows = gate.shared_inputs(settings, rule, dates[-1])
    tape, fortive = gate.fortive_inputs(raw)
    corrected, cash_terms = original.m03_rollins.overlay(original.development.actions.apply)(
        tape, date.fromisoformat(plan['pvh_branch']), through_september=True)
    control, rights, rights_terms = original.year_end.extend(corrected)
    shock = frozen['shock']
    stress, start_close, shock_close = original.shock_inputs(control, shock)
    sessions = pd.DatetimeIndex(pd.read_csv(gate.replay.s06_scenarios.CALENDAR, usecols=['date'])['date'])
    modified = original.shock_windows(windows, sessions, rule, shock['security_id'],
                                      date.fromisoformat(shock['execution']), float(shock_close / start_close))
    ordinals = {day: index for index, day in enumerate(windows)}
    seeds = {day: gate_config['evaluation_seed'] + 100 * index for day, index in ordinals.items()}
    outcomes = {}

    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as directory:
        money.prec = 40
        receipts = {}

        @lru_cache(maxsize=2)
        def design_at(branch, day):
            variant = branch if day in modified else 'common'
            design_key = variant, day
            if design_key not in receipts:
                window = modified[day] if variant == 'stress' else windows[day]
                names, history, law, covariance, targets, factors, digest = gate.design_for(
                    window, rule, config, gate_config['selection_seed'] + ordinals[day])
                target = Path(directory) / f'{variant}-{day}.npy'
                np.save(target, factors)
                receipts[design_key] = names, history, law, covariance, targets, target, digest
                print('design', variant, day, len(names), flush=True)
            names, history, law, covariance, targets, path, digest = receipts[design_key]
            return names, history, law, covariance, targets, np.load(path, mmap_mode='r'), digest

        for branch, source in (('control', control), ('stress', stress)):
            candidate, account = gate.through(source, settings, dates[-1])
            initial = D(account['initial_capital_usd'])
            select = original.development.schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
            methods = {}
            with rights.adapt(), patch.object(gate, 'choose_orders', select), patch.object(
                gate, 'independent_assess', original.development.active_independent_assess,
            ):
                for method in frozen['methods']:
                    active = gate.ledger_case(method, candidate, account, lambda day: design_at(branch, day),
                                              seeds.__getitem__, gate_config['grid'], config, profile)
                    observed = tuple(row['date'] for row in active[2])
                    methods[method] = json.loads(json.dumps(original.development.compact_case(active, observed),
                                                           allow_nan=False))
                    print('replay', branch, method, observed[-1], methods[method]['stop'], flush=True)
            outcomes[branch] = methods

        comparisons = {method: compare(outcomes['control'][method], outcomes['stress'][method],
                                       calendar, initial, windows, shock) for method in frozen['methods']}

    data, code = gate.replay.joint.stage_receipts(raw[-1])
    return {
        'protocol': plan,
        'frozen_shock': shock,
        'profile': profile,
        'initial_capital_usd': str(initial),
        'target_last_mark': calendar[-1],
        'opening_to_terminal_expected_marks': len(calendar),
        'nominal_closes_usd': {'control': str(start_close), 'stress': str(shock_close)},
        'adjusted_signal_windows_affected': list(map(str, modified)),
        'roster_sizes_by_signal': {str(day): len(names) for day, (names, _) in windows.items()},
        'methods': comparisons,
        'traces': outcomes,
        'cash_corrections': [fortive, cash_terms],
        'rights': rights_terms,
        'inputs': [*data, *code, *map(file_info, (PROTOCOL, ROOT / plan['frozen_shock_protocol'],
                                                Path(original.__file__), Path(__file__)))],
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    trace_path = OUT / 'result.json.gz'
    raw = original.payload(result)
    summary = {field: value for field, value in result.items() if field != 'traces'}
    summary['trace_hashes'] = {case: {key: gate.ledger_hash(rows) for key, rows in methods.items()}
                               for case, methods in result['traces'].items()}
    summary['full_result'] = trace_path.name
    for path, content in ((trace_path, gzip.compress(raw, mtime=0)),
                          (OUT / 'summary.json', original.payload(summary))):
        if args.check:
            assert path.read_bytes() == content
        else:
            path.write_bytes(content)


if __name__ == '__main__':
    main()
