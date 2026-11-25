"""Run paired adaptive policies on dated wide tapes and declared shocks."""

import argparse
from datetime import date
from decimal import Decimal, localcontext
from functools import lru_cache
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.algorithm_growth.round8.m05 import replay as historic
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PLAN = HERE / 'protocol.json'
gate = historic.gate
stress = historic.stress
development = historic.development


def triggered_tape(tape, windows, date_index, rule, execution, factor, interrupted):
    marks, events, signals, clocks, releases, tape_quotes, halts, trade_keys, universe, inputs = tape
    assert execution not in signals
    adjustment = Decimal(factor)
    adjusted_marks = marks.copy()
    mask = adjusted_marks.index.get_level_values('date') == pd.Timestamp(execution)
    nominal = adjusted_marks.loc[mask, gate.replay.joint.MARK]
    stressed = (nominal * float(adjustment)).round(2)
    assert not nominal.empty and stressed.isna().equals(nominal.isna())
    assert (stressed.dropna() > 0).all()
    adjusted_marks.loc[mask, gate.replay.joint.MARK] = stressed
    adjusted_windows = dict(windows)
    for signal, (names, numbers) in windows.items():
        if signal < execution:
            continue
        sessions = date_index[date_index <= pd.Timestamp(signal)][-rule['historical_sessions']:]
        assert len(sessions) == len(numbers) and sessions[-1] == pd.Timestamp(signal)
        if pd.Timestamp(execution) in sessions:
            revised = numbers.copy()
            revised[sessions.get_loc(pd.Timestamp(execution))] *= float(adjustment)
            adjusted_windows[signal] = names, revised
    allowed = {(trade_day, key) for trade_day, key in trade_keys if trade_day != execution} if interrupted else trade_keys
    return (adjusted_marks, events, signals, clocks, releases, tape_quotes, halts, allowed, universe, inputs), adjusted_windows


def common_prefix(reference, alternative, cutoff):
    for field in ('daily_common', 'orders_common', 'fills_common'):
        def day(row):
            return row['date'] if field == 'daily_common' else row[0]

        before, after = ([row for row in trace[field] if day(row) < cutoff]
                         for trace in (reference, alternative))
        assert before == after, field
    for day, decision in reference['decisions'].items():
        if day >= cutoff:
            continue
        other = alternative['decisions'][day]
        assert {k: v for k, v in decision.items() if k != 'after_trade'} == {
            k: v for k, v in other.items() if k != 'after_trade'
        }


def pack(case, chronology, initial):
    trace = json.loads(json.dumps(development.compact_case(case, tuple(row['date'] for row in case[2])),
                                  allow_nan=False))
    dates = [row['date'] for row in trace['daily_common']]
    assert dates and dates == chronology[:len(dates)]
    assert trace['accounting_full_own_trace']['maximum_nav_error_usd'] == '0'
    complete = trace['stop'] is None and dates == chronology
    terminal = Decimal(trace['daily_common'][-1]['nav_usd'])
    floor = min(Decimal(row['nav_usd']) for row in trace['daily_common'])
    return {
        'complete': complete, 'last_mark': dates[-1], 'last_nav_usd': str(terminal),
        'terminal_loss_usd': str(initial - terminal) if complete else None,
        'loss_from_origin_usd': str(initial - floor) if complete else None,
        'maximum_drawdown': max(Decimal(row['drawdown']) for row in trace['daily_common']).__str__(),
        'reconciled_marks': len(dates), 'trace': trace,
    }


def run(origin):
    plan = load_json(PLAN)
    assert str(origin) in plan['donors']
    started = monotonic()
    settings, config, rule, gate_config = stress.annual.execution_settings(load_json(stress.PROTOCOL))
    dates = stress.annual.exchange_dates(origin, plan['horizon_sessions'], 0)
    last = dates[-1]
    chronology = [str(day) for day in dates]
    raw, windows = historic.inputs(origin, last, rule)
    pvh_day = date.fromisoformat(plan['pvh_ex_date'])
    cash_terms = [row for row in load_json(historic.ROUND7)['dated_cash_rights']
                  if str(origin) <= row['archived_ex_date'] <= str(last)]
    amended, rights, evidence = historic.overlay(raw, pvh_day, cash_terms)
    base, settings = gate.through(amended, {**settings, 'first_session': str(origin)}, last)
    assert list(base[3]) == list(dates) and set(base[2]) == set(windows)
    execution_days = [pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() for frame in base[2].values()]
    assert execution_days == sorted(set(execution_days))
    execution = execution_days[plan['stress_execution_number'] - 1]
    calendar_path = gate.replay.s06_scenarios.CALENDAR
    date_index = pd.DatetimeIndex(pd.read_csv(calendar_path, usecols=['date']).date)
    changed, revised = triggered_tape(base, windows, date_index, rule, execution, plan['stress_price_factor'], False)
    interruption = {pair for pair in changed[7] if pair[0] != execution}
    assert not interruption.intersection({pair for pair in changed[7] if pair[0] == execution})
    scenarios = {
        'archive': (base, windows),
        'gap': (changed, revised),
        'gap_and_interruption': ((*changed[:7], interruption, *changed[8:]), revised),
    }
    initial = Decimal(settings['initial_capital_usd'])
    index = {day: number for number, day in enumerate(windows)}
    seeds = {day: gate_config['evaluation_seed'] + 100 * number for day, number in index.items()}
    results = {}
    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as directory:
        money.prec = 40
        shapes = {}

        @lru_cache(maxsize=2)
        def design(key, day):
            if (key, day) not in shapes:
                selected = windows[day] if key == 'archive' else revised[day]
                names, history, law, covariance, targets, factors, digest = gate.design_for(
                    selected, rule, config, gate_config['selection_seed'] + index[day])
                filename = Path(directory) / f'{key}_{day}.npy'
                np.save(filename, factors)
                shapes[key, day] = names, history, law, covariance, targets, filename, digest
            names, history, law, covariance, targets, filename, digest = shapes[key, day]
            return names, history, law, covariance, targets, np.load(filename, mmap_mode='r'), digest

        with rights.adapt(), patch.object(gate, 'ORIGIN', origin), \
                patch.object(gate, 'independent_assess', development.active_independent_assess):
            for scenario, (market, _) in scenarios.items():
                for cap in plan['caps']:
                    grid = [item for item in gate_config['grid'] if item <= cap]
                    assert 0 in grid and grid
                    for profile_id in plan['profiles']:
                        profile = config['profiles'][profile_id]
                        order = development.schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
                        with patch.object(gate, 'choose_orders', order):
                            for method in plan['methods']:
                                def design_at(day):
                                    variant = 'archive' if scenario == 'archive' or revised[day] is windows[day] else 'gap'
                                    return design(variant, day)

                                case = gate.ledger_case(method, market, settings, design_at, seeds.__getitem__,
                                                        grid, config, profile)
                                result = pack(case, chronology, initial)
                                key = scenario, str(cap), profile_id, method
                                results[key] = result
                                if scenario != 'archive':
                                    reference = results['archive', *key[1:]]['trace']
                                    common_prefix(reference, result['trace'], str(execution))
                                if scenario == 'gap_and_interruption':
                                    assert all(row[0] != str(execution) for row in result['trace']['fills_common'])
                                print(origin, *key, result['last_mark'], result['complete'], flush=True)
    stock_inputs, stock_code = gate.replay.joint.stage_receipts(raw[-1])
    model = load_json(gate.replay.PROTOCOL)
    files = [*stock_inputs, *stock_code, *map(file_info, (
        PLAN, Path(__file__), historic.ROUND7, Path(historic.__file__), calendar_path, gate.PROTOCOL,
        gate.released.MANIFEST, gate.released.ADMISSIONS, gate.released.BARS, gate.released.WINDOWS,
        *(historic.ROOT / model[key] for key in ('s04_protocol', 's06_protocol', 'path_protocol')),
    ))]
    elapsed = monotonic() - started
    return {
        'protocol': plan['id'], 'base_close': str(origin), 'end_close': str(last),
        'affected_execution': str(execution), 'roster_by_date': {str(day): len(x[0]) for day, x in windows.items()},
        'source_evidence': evidence, 'input_receipts': list({item['path']: item for item in files}.values()),
        'elapsed_seconds': round(elapsed, 3), 'within_budget': elapsed <= plan['per_donor_runtime_budget_seconds'],
        'outcomes': {'/'.join(key): value for key, value in results.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', type=date.fromisoformat, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.origin)
    target = HERE / f'{args.origin}.json.gz'
    if args.check:
        existing = json.loads(gzip.decompress(target.read_bytes()))
        assert {k: v for k, v in existing.items() if k != 'elapsed_seconds'} == {
            k: v for k, v in result.items() if k != 'elapsed_seconds'}
    else:
        target.write_bytes(gzip.compress(stress.payload(result), mtime=0))


if __name__ == '__main__':
    main()
