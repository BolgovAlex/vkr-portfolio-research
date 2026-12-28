"""Run all M03 policies on the predeclared first 24 development intervals."""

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

from tools.s09 import m03_long_entry_probe as entry
from tools.s09 import m03_wide_development as development
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m03_long_common'
PROTOCOL = OUT / 'protocol.json'


def scenario_windows(signals, rule, start, end):
    calendar = pd.read_csv(gate.replay.s06_scenarios.CALENDAR,
                           usecols=['date', 'daily_bar_available_at_utc'], parse_dates=['date']).set_index('date')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    warmup = rule['historical_sessions']
    bounds = [('signal_date', '>=', pd.Timestamp(start)), ('signal_date', '<', pd.Timestamp(end))]
    released = gate.released
    manifest = load_json(released.MANIFEST)
    assert manifest['outputs'] == [file_info(released.BARS), file_info(released.WINDOWS)]
    assert file_info(released.ADMISSIONS) in manifest['inputs']
    admissions = pd.read_parquet(released.ADMISSIONS, filters=bounds).merge(
        pd.read_parquet(released.WINDOWS, filters=bounds),
        on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one',
    )
    first = calendar.loc[:pd.Timestamp(start)].tail(warmup).index[0]
    bars = pd.read_parquet(released.BARS, filters=[('session_date', '>=', first),
                                                   ('session_date', '<=', pd.Timestamp(end))])
    windows = {}
    for day, frame in signals.items():
        names, prices = released.month_inputs(frame, pd.Timestamp(day), warmup, admissions, bars, calendar)
        dated = frame[['security_id', 'close_nominal_candidate_usd']].merge(names, on='security_id', validate='one_to_one')
        eligible = dated.loc[dated.close_nominal_candidate_usd.gt(0)
                             & dated.provider_ticker.isin(prices.columns[prices.notna().all()])].sort_values('security_id')
        windows[day] = tuple(eligible.security_id), prices[eligible.provider_ticker].to_numpy(copy=True)
    return windows


def baseline_events(tape):
    marks, events, *remaining = tape
    copied = dict(events)
    for terms in entry.ISSUER_CONFIRMED_TERMS:
        day, key = date.fromisoformat(terms['ex_date']), terms['security_id']
        original = copied[day][key]
        assert original.cash_failure and not original.basis_failure and original.split_ratio == 1
        assert original.source_symbol == terms['ticker']
        assert terms['declared_date'] < terms['ex_date'] <= terms['record_date'] <= terms['pay_date']
        event = original._replace(cash_failure=False, cash_usd=float(terms['amount']),
                                  payable_on=pd.Timestamp(terms['pay_date']),
                                  event_evidence=terms['issuer_notice'],
                                  event_status='issuer_dividend_evidenced')
        copied[day] = {**copied[day], key: event}
    return marks, copied, *remaining


def completed_intervals(tape, common):
    dates = set(common)
    executions = [pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() for frame in tape[2].values()]
    assert executions == sorted(set(executions))
    return [[str(left), str(right)] for left, right in zip(executions, executions[1:])
            if left in dates and right in dates]


def causality_check(runs, tape, settings, design_at, seeds, grid, config, profile):
    baseline = runs['markowitz'][0]
    first_fill = next(row for row in baseline[2] if row[2] > 0)
    day, key = first_fill[:2]
    first_tape, first_settings = gate.through(tape, settings, day)
    marks = first_tape[0].copy()
    point = pd.Timestamp(day), key
    marks.at[point, gate.replay.joint.MARK] *= 1.2
    altered = gate.ledger_case('markowitz', (marks, *first_tape[1:]), first_settings,
                               design_at, seeds, grid, config, profile)
    assert [row for row in baseline[1] if row[0] < day] == altered[0][1]
    assert [row for row in baseline[3] if row[0] < day] == [row for row in altered[0][3] if row[0] < day]
    assert all(row[:2] != (day, key) for row in altered[0][2])
    return {'method': 'markowitz', 'date': str(day), 'security_id': key, 'multiplier': '1.20',
            'orders_unchanged': True, 'prior_nav_unchanged': True, 'original_execution_eliminated': True,
            'independent_nav_error': altered[1]['maximum_nav_error_usd']}


def run(overlay=None, *, precision=40):
    protocol = load_json(PROTOCOL)
    settings, tape = entry.stage_inputs()
    start = date.fromisoformat(protocol['first_signal'])
    end = date.fromisoformat(protocol['last_session'])
    assert start == entry.START and end == entry.END
    base_s09 = load_json(gate.replay.PROTOCOL)
    rule = load_json(ROOT / base_s09['s06_protocol'])
    config = load_json(ROOT / base_s09['path_protocol'])
    gate_protocol = load_json(gate.PROTOCOL)
    profile = config['profiles'][protocol['profile']]
    grid = gate_protocol['grid']
    windows = scenario_windows(tape[2], rule, start, end)
    expected, cfo = entry.nominations(tape[2])
    assert {day: names for day, (names, _) in windows.items()} == expected
    width = min(len(names) for names, _ in windows.values())
    assert width >= protocol['fallback_width']
    width_gate = protocol['minimum_signal_width'] if width >= protocol['minimum_signal_width'] else protocol['fallback_width']
    settings = {**settings, 'first_session': str(start), 'last_session': str(end),
                'last_signal': str(max(windows)), 'commission_bps_per_side': protocol['fee_bps_per_side']}
    inputs = baseline_events(tape)
    evidence = None
    if overlay:
        inputs, evidence = overlay(inputs)
        assert inputs[2] is tape[2] and inputs[3] is tape[3], 'Evidence updates cannot reselect the historical portfolio.'
    index = {day: number for number, day in enumerate(windows)}
    seeds = {day: gate_protocol['evaluation_seed'] + 100 * number for day, number in index.items()}

    with localcontext() as context, threadpool_limits(limits=1), TemporaryDirectory() as directory:
        context.prec = precision
        files = {}

        @lru_cache(maxsize=2)
        def design_at(day):
            if day not in files:
                names, history, law, covariance, targets, factors, digest = gate.design_for(
                    windows[day], rule, config, gate_protocol['selection_seed'] + index[day],
                )
                path = Path(directory) / f'{day}.npy'
                np.save(path, factors)
                files[day] = names, history, law, covariance, targets, path, digest
            names, history, law, covariance, targets, path, digest = files[day]
            return names, history, law, covariance, targets, np.load(path, mmap_mode='r'), digest

        days_by_seed = {seed: day for day, seed in seeds.items()}
        choose = development.schedule_hook(profile, config, days_by_seed, {})
        with patch.object(gate, 'ORIGIN', start), patch.object(gate, 'choose_orders', choose), \
                patch.object(gate, 'independent_assess', development.active_independent_assess):
            runs, common, quarter = development.evaluate(inputs, settings, design_at, seeds.__getitem__,
                                                           grid, config, profile, end)
            fresh_choice = development.schedule_hook(profile, config, days_by_seed, {})
            with patch.object(gate, 'choose_orders', fresh_choice):
                causal = causality_check(runs, inputs, settings, design_at, seeds.__getitem__, grid, config, profile)
    months = completed_intervals(inputs, common)
    counterpart = [file_info(ROOT / path) for path in (base_s09['s06_protocol'], base_s09['path_protocol'])]
    stage_inputs, stage_code = gate.replay.joint.stage_receipts(tape[-1])
    receipts = [file_info(path) for path in (PROTOCOL, entry.OUT, gate.PROTOCOL, Path(entry.__file__),
                                             Path(development.__file__), Path(gate.__file__), Path(__file__),
                                             gate.released.MANIFEST, ROOT / 'research/stages/s04/long_3bp/result.json')]
    return {'protocol': protocol['id'], 'planned_completed_months': protocol['target_completed_months'],
            'completed_common_months': len(months), 'completed_months_schedule': months,
            'first_common_mark': str(common[0]), 'last_common_mark': str(common[-1]), 'common_marks': len(common),
            'ablation_common_marks': len(quarter), 'enforced_coverage_width': width_gate, 'coverage': cfo,
            'methods': {method: development.compact_case(result, common if method in gate.METHODS else quarter)
                        for method, result in runs.items()},
            'causality': causal, 'evidence_edition': evidence,
            'fixed_position_path_risk_only': True,
            'receipts': list({row['path']: row for row in [*receipts, *counterpart, *stage_inputs, *stage_code]}.values())}


def save(result, name, check):
    full = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    summary = {**result, 'methods': {
        method: {key: value for key, value in report.items()
                 if key not in {'daily_common', 'orders_common', 'fills_common', 'decisions'}}
        for method, report in result['methods'].items()}}
    summary['archive'] = f'{name}.json.gz'
    compact = json.dumps(summary, indent=2, ensure_ascii=False) + '\n'
    summary_path, archive_path = OUT / f'{name}_summary.json', OUT / f'{name}.json.gz'
    if check:
        assert gzip.decompress(archive_path.read_bytes()) == full.encode()
        assert summary_path.read_text() == compact
    else:
        archive_path.write_bytes(gzip.compress(full.encode(), mtime=0))
        summary_path.write_text(compact)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    save(run(), 'baseline', args.check)


if __name__ == '__main__':
    main()
