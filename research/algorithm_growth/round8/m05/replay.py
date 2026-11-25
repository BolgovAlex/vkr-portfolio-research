"""Replay a dated wide historical window with the published conditional execution model."""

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

from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_entry_probe as entry
from tools.s09 import m05_moving_roster_strict as strict
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / 'protocol.json'
ROUND7 = ROOT / 'research/algorithm_growth/round7/m05/result.json'
stress = strict.original
gate = strict.gate
development = stress.development


def inputs(first, last, rule):
    policy = entry.long_baseline
    source = policy.prior.load_r4_inputs()
    marks, events, signals, clocks, *rest = source
    stage_end = date(2020, 12, 31)
    signals = {day: frame for day, frame in signals.items() if first <= day < stage_end}
    clocks = {day: value for day, value in clocks.items() if first <= day <= stage_end}
    marks = marks.loc[pd.IndexSlice[pd.Timestamp(first):pd.Timestamp(stage_end), :], :]
    staged = (marks, {day: rows for day, rows in events.items() if day in clocks},
              signals, clocks, *rest)
    all_windows = common.scenario_windows({day: frame for day, frame in signals.items()
                                          if pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() <= last},
                                          rule, first, last)
    return staged, all_windows


def overlay(tape, pvh_day, verified_cash):
    original_trades = tape[7]
    tape, fortive = gate.fortive_inputs(tape)
    tape, inherited_cash = stress.m03_rollins.overlay(development.actions.apply)(
        tape, pvh_day, through_september=True)
    tape, rights, rights_terms = stress.year_end.extend(tape)
    marks, events, *rest = tape
    assert tape[7] <= original_trades
    events = dict(events)
    additional = []
    for row in verified_cash:
        archived_day = date.fromisoformat(row['archived_ex_date'])
        key = row['security_id']
        day = pvh_day if row.get('ex_date_alternatives') else date.fromisoformat(row['ex_date'])
        action = events.get(day, {}).get(key)
        if action is not None and not action.cash_failure and not action.basis_failure:
            assert gate.D(str(action.cash_usd)) == gate.D(row['amount_usd'])
            assert action.payable_on.date().isoformat() == row['pay_date']
            continue
        assert archived_day == day and action is not None
        assert action.source_symbol == row['ticker'] and not action.basis_failure and action.split_ratio == 1
        assert marks.at[(pd.Timestamp(day), key), gate.replay.joint.MARK] > 0
        assert (day, key) not in tape[7]
        events[day] = {**events[day], key: action._replace(
            cash_failure=False, cash_usd=float(row['amount_usd']), payable_on=pd.Timestamp(row['pay_date']),
            event_evidence=row['source'], event_status=row['evidence'],
        )}
        additional.append(row)
    return (marks, events, *rest), rights, {
        'cash': additional, 'ftv': fortive, 'inherited_cash': inherited_cash, 'rights': rights_terms,
    }


def run(profile_name, pvh_day):
    protocol = load_json(PROTOCOL)
    first, last = (date.fromisoformat(protocol[field]) for field in ('first_signal', 'last_session'))
    assert profile_name in protocol['profiles'] and pvh_day.isoformat() in protocol['pvh_ex_dates']
    published = load_json(stress.PROTOCOL)
    settings, config, rule, gate_config = stress.annual.execution_settings(published)
    profile = config['profiles'][profile_name]
    assert settings['commission_bps_per_side'] == protocol['commission_bps_per_side']
    dates = stress.annual.exchange_dates(first, protocol['horizon_sessions'], 0)
    assert dates[-1] == last
    chronology = [str(day) for day in dates]
    frozen = load_json(ROUND7)
    stage, windows = inputs(first, last, rule)
    assert len(windows) == 12
    coverage = frozen['windows'][str(last)]
    assert (min(len(x[0]) for x in windows.values()), max(len(x[0]) for x in windows.values())) == (
        coverage['roster_minimum'], coverage['roster_maximum'])
    market, rights, added = overlay(stage, pvh_day, frozen['dated_cash_rights'])
    restricted, settings = gate.through(market, {**settings, 'first_session': str(first)}, last)
    assert list(restricted[3]) == list(dates) and set(restricted[2]) == set(windows)
    index = {day: ordinal for ordinal, day in enumerate(windows)}
    seeds = {day: gate_config['evaluation_seed'] + 100 * ordinal for day, ordinal in index.items()}
    initial = gate.D(settings['initial_capital_usd'])
    with threadpool_limits(limits=1), localcontext() as context, TemporaryDirectory() as workspace:
        context.prec = 40
        receipts = {}

        @lru_cache(maxsize=2)
        def design(day):
            if day not in receipts:
                names, history, law, covariance, targets, factors, digest = gate.design_for(
                    windows[day], rule, config, gate_config['selection_seed'] + index[day])
                target = Path(workspace) / f'{day}.npy'
                np.save(target, factors)
                receipts[day] = names, history, law, covariance, targets, target, digest
            names, history, law, covariance, targets, target, digest = receipts[day]
            return names, history, law, covariance, targets, np.load(target, mmap_mode='r'), digest

        hook = development.schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
        branches = {}
        with rights.adapt(), patch.object(gate, 'ORIGIN', first), patch.object(gate, 'choose_orders', hook), \
                patch.object(gate, 'independent_assess', development.active_independent_assess):
            for method in protocol['methods']:
                case = gate.ledger_case(method, restricted, settings, design, seeds.__getitem__,
                                        gate_config['grid'], config, profile)
                trace = json.loads(json.dumps(development.compact_case(case, tuple(row['date'] for row in case[2])),
                                              allow_nan=False))
                branches[method] = {'metrics': strict.summarize(trace, chronology, initial, windows), 'trace': trace}
                print(method, trace['last_mark'], trace['stop'], flush=True)
    evidence, code = gate.replay.joint.stage_receipts(stage[-1])
    scenario = load_json(gate.replay.PROTOCOL)
    config_paths = [ROOT / scenario[field] for field in ('s04_protocol', 's06_protocol', 'path_protocol')]
    released = gate.released
    dependencies = (
        PROTOCOL, ROUND7, stress.PROTOCOL, gate.replay.PROTOCOL, gate.PROTOCOL, *config_paths,
        gate.replay.s06_scenarios.CALENDAR, released.MANIFEST, released.ADMISSIONS, released.BARS, released.WINDOWS,
        Path(__file__), Path(common.__file__), Path(development.__file__), Path(gate.__file__),
        Path(stress.year_end.__file__), Path(strict.__file__), Path(released.__file__),
    )
    return {
        'protocol': protocol, 'profile': profile_name, 'pvh_ex_date': str(pvh_day),
        'signal_widths': {str(day): len(batch[0]) for day, batch in windows.items()},
        'common_marks': min(item['metrics']['marks'] for item in branches.values()),
        'branches': branches, 'added_evidence': added,
        'inputs': list({row['path']: row for row in [*evidence, *code, *map(file_info, dependencies)]}.values()),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--pvh', type=date.fromisoformat, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.profile, args.pvh)
    path = HERE / f'{args.profile}_{args.pvh}.json.gz'
    payload = stress.payload(result)
    if args.check:
        assert gzip.decompress(path.read_bytes()) == payload
    else:
        path.write_bytes(gzip.compress(payload, mtime=0))


if __name__ == '__main__':
    main()
