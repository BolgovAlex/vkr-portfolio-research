"""Replay a predeclared one-close gap on the dated M03 moving roster."""

from argparse import ArgumentParser
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, localcontext
from functools import lru_cache
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import m03_rollins, m03_wide_development as development, m03_wide_year_end as year_end
from tools.s09 import m05_policy_year as annual
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m05_moving_roster_stress'
PROTOCOL = OUT / 'protocol.json'
gate = development.gate
D = gate.D


def order_and_fill(trace):
    orders = {day: {key: [quantity, limit] for key, quantity, limit in batch}
              for day, batch in trace['orders_common']}
    fills = defaultdict(dict)
    for day, key, quantity, price, fee in trace['fills_common']:
        assert key not in fills[day]
        fills[day][key] = [quantity, price, fee]
    return orders, fills


def select_shock(control, tape, windows):
    """Find the first archived full exit after an eligibility removal and same-signal split."""
    orders, fills = order_and_fill(control)
    previous = set()
    for signal, (names, _) in windows.items():
        decision = control['decisions'][str(signal)]
        execution = decision['after_trade']['execution_session']
        for key in sorted(previous - set(names)):
            events = tape[1].get(signal, {})
            if key not in events or events[key].split_ratio == 1:
                continue
            held = D(decision['signal_positions'].get(key, 0))
            order = orders[str(signal)].get(key)
            fill = fills[execution].get(key)
            if held and order and fill and D(order[0]) == D(fill[0]) == -held:
                assert (date.fromisoformat(execution), key) in tape[7]
                return str(signal), execution, key
        previous = set(names)
    raise ValueError('No eligible archived exit after the specified split')


def shock_inputs(tape, settings):
    stamp = date.fromisoformat(settings['execution'])
    key = settings['security_id']
    row = pd.Timestamp(stamp), key
    assert key not in tape[1].get(stamp, {}) and (stamp, key) not in tape[6]
    original = D(str(tape[0].at[row, year_end.MARK]))
    changed = (original * D(settings['multiplier'])).quantize(D('.01'), rounding=ROUND_HALF_UP)
    assert 0 < changed < original
    marks = tape[0].copy()
    marks.at[row, year_end.MARK] = float(changed)
    return (marks, *tape[1:]), original, changed


def shock_windows(windows, sessions, rule, key, stamp, multiplier):
    modified = {}
    for day, (names, history) in windows.items():
        if day < stamp or key not in names:
            continue
        history_sessions = sessions[sessions <= pd.Timestamp(day)][-rule['historical_sessions']:]
        assert len(history_sessions) == len(history) and history_sessions[-1] == pd.Timestamp(day)
        if pd.Timestamp(stamp) not in history_sessions:
            continue
        updated = history.copy()
        updated[history_sessions.get_loc(pd.Timestamp(stamp)), names.index(key)] *= multiplier
        modified[day] = names, updated
    return modified


def clipped_control(trace, end):
    return {
        'daily_common': [row for row in trace['daily_common'] if row['date'] <= end],
        'orders_common': [row for row in trace['orders_common'] if row[0] <= end],
        'fills_common': [row for row in trace['fills_common'] if row[0] <= end],
        'decisions': {day: row for day, row in trace['decisions'].items()
                      if row['after_trade']['execution_session'] <= end},
    }


def exact_prefix(control, stress, shock):
    for field in ('daily_common', 'orders_common', 'fills_common'):
        def prefix(trace):
            return [row for row in trace[field] if
                    (row['date'] if field == 'daily_common' else row[0]) < shock]
        assert prefix(control) == prefix(stress), field


def roster_trades(trace, windows):
    """Keep analytical membership separate from owned quantities and actual fills."""
    orders, fills = order_and_fill(trace)
    observations = {}
    previous = set()
    for day, (names, _) in windows.items():
        label = str(day)
        names = set(names)
        if label not in trace['decisions']:
            break
        decision = trace['decisions'][label]
        after = decision['after_trade']
        execution = after['execution_session']
        entered, left = names - previous, previous - names
        if previous and (entered or left):
            submitted = orders[label]
            traded = fills[execution]
            held = decision['signal_positions']
            positions = after['positions']
            observations[label] = {
                'execution': execution,
                'eligible': len(names),
                'entered': len(entered),
                'left': len(left),
                'risk_status': decision['status'],
                'entry_fills': {key: traded[key] for key in sorted(entered & traded.keys())
                                if D(traded[key][0]) > 0},
                'exits': {key: {'signal_units': held[key], 'submitted': submitted.get(key),
                                'fill': traded.get(key), 'closing_units': positions.get(key, '0')}
                          for key in sorted(left & held.keys())},
                'off_roster_closing_positions': {key: positions[key] for key in sorted(positions.keys() - names)},
                'fixed_target_passed': after['fixed_target_passed'],
            }
        previous = names
    return observations


def measure(trace, initial, windows):
    daily = trace['daily_common']
    terminal = D(daily[-1]['nav_usd'])
    return {
        'last_mark': daily[-1]['date'],
        'marks': len(daily),
        'terminal_nav_usd': str(terminal),
        'terminal_loss_usd': str(initial - terminal),
        'maximum_drawdown': str(max(D(row['drawdown']) for row in daily)),
        'fills': len(trace['fills_common']),
        'fees_usd': str(sum((D(row[4]) for row in trace['fills_common']), D(0))),
        'roster_trades': roster_trades(trace, windows),
    }


def analyze(active, control, windows, dates, shock, method, initial, old_close, new_close):
    actual = clipped_control(control, str(dates[-1]))
    observed_dates = tuple(row['date'] for row in active[2])
    assert observed_dates == dates[:len(observed_dates)]
    computed = json.loads(json.dumps(development.compact_case(active, observed_dates), allow_nan=False))
    assert [row['date'] for row in actual['daily_common']] == list(map(str, dates))
    exact_prefix(actual, computed, shock['execution'])
    old, new = (measure(trace, initial, windows) for trace in (actual, computed))
    signal, key = shock['signal'], shock['security_id']
    if method == 'kelly':
        archived_exit = old['roster_trades'][signal]['exits'][key]
        altered_exit = new['roster_trades'][signal]['exits'][key]
        order, fill = archived_exit['submitted'], archived_exit['fill']
        assert altered_exit['submitted'] == order and not altered_exit['fill']
        assert D(fill[1]) == old_close and new_close < D(order[1]) <= old_close
        assert D(archived_exit['closing_units']) == 0
        assert D(altered_exit['closing_units']) == D(altered_exit['signal_units']) == -D(order[0])
    gap_day = shock['execution']
    accounting = [{row['date']: row for row in trace['daily_common']} for trace in (actual, computed)]
    gap_day_deltas = {
        field: str(D(accounting[1][gap_day][field]) - D(accounting[0][gap_day][field]))
        for field in ('nav_usd', 'settled_cash_usd', 'unsettled_sales_usd', 'marked_positions_usd')
    }
    if method == 'kelly':
        quantity = -D(archived_exit['fill'][0])
        fees_saved = D(archived_exit['fill'][2])
        assert D(gap_day_deltas['nav_usd']) == quantity * (new_close - old_close) + fees_saved
        assert D(gap_day_deltas['unsettled_sales_usd']) == -quantity * old_close + fees_saved
        assert D(gap_day_deltas['settled_cash_usd']) == 0
    complete = observed_dates == dates
    if not complete:
        new['terminal_loss_usd'] = None
        new['ending_nav_at_stop_usd'] = new.pop('terminal_nav_usd')
    outcome = {
        'control': old,
        'stress': new,
        'exact_presubmission_orders_and_pre_gap_account': True,
        'gap_day_stress_minus_control_usd': gap_day_deltas,
        'same_dated_orders_fills_and_accounts': all(actual[field] == computed[field] for field in
                                                   ('daily_common', 'orders_common', 'fills_common')),
        'control_traces': {field: gate.ledger_hash(actual[field])
                           for field in ('daily_common', 'orders_common', 'fills_common')},
        'stress_traces': {field: computed[field] for field in
                          ('daily_common', 'orders_common', 'fills_common', 'decisions')},
        'stop': computed['stop'],
        'stress_refusals': computed['execution_refusals_full_trace'],
        'stress_independent_accounting': computed['accounting_full_own_trace'],
        'terminal_loss_delta_usd': str(D(new['terminal_loss_usd']) - D(old['terminal_loss_usd']))
        if complete else None,
    }
    return outcome


def run():
    protocol = load_json(PROTOCOL)
    shock = protocol['shock']
    archive_info = file_info(year_end.OUT)
    assert archive_info['sha256'] == protocol['archived_control_sha256']
    archive = json.loads(gzip.decompress(year_end.OUT.read_bytes()))
    settings, config, rule, gate_config = annual.execution_settings(protocol)
    profile = config['profiles'][protocol['profiles'][0]]
    dates = annual.exchange_dates(date.fromisoformat(protocol['origin']), protocol['horizon'], 0)
    tape, windows = gate.shared_inputs(settings, rule, dates[-1])
    tape, ftv = gate.fortive_inputs(tape)
    sessions = pd.DatetimeIndex(pd.read_csv(gate.replay.s06_scenarios.CALENDAR, usecols=['date'])['date'])
    labels = protocol['pvh_branches']
    histories, results = None, {}
    ordinal = {day: index for index, day in enumerate(windows)}
    seeds = {day: gate_config['evaluation_seed'] + 100 * index for day, index in ordinal.items()}
    rollins = m03_rollins.overlay(development.actions.apply)

    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as directory:
        money.prec = 40
        memo = {}

        @lru_cache(maxsize=2)
        def make_design(day):
            if day not in memo:
                names, history, law, covariance, weights, factors, digest = gate.design_for(
                    histories.get(day, windows[day]), rule, config, gate_config['selection_seed'] + ordinal[day],
                )
                path = Path(directory) / f'{day}.npy'
                np.save(path, factors)
                memo[day] = names, history, law, covariance, weights, path, digest
                print('design', day, len(names), flush=True)
            names, history, law, covariance, weights, path, digest = memo[day]
            return names, history, law, covariance, weights, np.load(path, mmap_mode='r'), digest

        for label in labels:
            cash_corrected, terms = rollins(tape, date.fromisoformat(label), through_september=True)
            observed, rights, year_end_terms = year_end.extend(cash_corrected)
            control = archive['pvh_cases'][label]['methods']
            assert select_shock(control['kelly'], observed, windows) == (
                shock['signal'], shock['execution'], shock['security_id'])
            market, previous_close, stressed_close = shock_inputs(observed, shock)
            if histories is None:
                histories = shock_windows(windows, sessions, rule, shock['security_id'],
                                          date.fromisoformat(shock['execution']), float(stressed_close / previous_close))
            candidate, account = gate.through(market, settings, dates[-1])
            initial = D(account['initial_capital_usd'])
            select = development.schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
            methods = {}
            with rights.adapt(), patch.object(gate, 'choose_orders', select), patch.object(
                gate, 'independent_assess', development.active_independent_assess,
            ):
                for method in protocol['methods']:
                    print('start', label, method, flush=True)
                    active = gate.ledger_case(method, candidate, account, make_design, seeds.__getitem__,
                                              gate_config['grid'], config, profile)
                    methods[method] = analyze(active, control[method], windows, dates, shock, method, initial,
                                              previous_close, stressed_close)
                    print('done', label, method, methods[method]['stress']['last_mark'], flush=True)
            results[label] = {
                'unperturbed_close_usd': str(previous_close),
                'perturbed_close_usd': str(stressed_close),
                'perturbed_signal_windows': list(map(str, histories)),
                'cash_evidence': terms,
                'rights_evidence': year_end_terms,
                'methods': methods,
            }
    inputs, code = gate.replay.joint.stage_receipts(tape[-1])
    receipts = {entry['path']: entry for entry in [
        *archive['receipts'], *archive['year_end_sources'], *inputs, *code, archive_info,
        file_info(PROTOCOL), file_info(Path(__file__)), file_info(Path(annual.__file__)),
    ]}
    return {
        'protocol': protocol,
        'end': str(dates[-1]),
        'roster_by_signal': {str(day): len(names) for day, (names, _) in windows.items()},
        'fortive_evidence': ftv,
        'pvh_cases': results,
        'receipts': list(receipts.values()),
    }


def payload(result):
    return (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    evidence = gzip.compress(payload(result), mtime=0)
    for branch in result['pvh_cases'].values():
        for method in branch['methods'].values():
            method['stress_traces'] = {key: gate.ledger_hash(rows) for key, rows in method['stress_traces'].items()}
    result['full_result'] = 'result.json.gz'
    summary = payload(result)
    for name, content in ((result['full_result'], evidence), ('summary.json', summary)):
        target = OUT / name
        if args.check:
            assert target.read_bytes() == content
        else:
            target.write_bytes(content)


if __name__ == '__main__':
    main()
