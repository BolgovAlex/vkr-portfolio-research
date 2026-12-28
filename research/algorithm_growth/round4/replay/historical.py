"""Execute a fixed archived target tape using fresh live holdings, cash and nominal limits."""

from argparse import ArgumentParser
from datetime import date
from decimal import localcontext
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import sys

import pandas as pd
from threadpoolctl import threadpool_limits

from harness import (D, HERE, METHODS, MODES, REPOSITORY, WORK, archive_fields, archive_parity, existing,
                     fixture_modules, matched_summary, risk_laws, risk_router, run_fixed)

sys.path.insert(0, str(existing(WORK / 'market', WORK / 'round4_market')))
from reconstruct import FIRST, LAST, build

ARCHIVE = WORK / 'evidence/year_end.json.gz'
ARCHIVE_HASH = '4e41c3fcc844ca1ac9ac143b5e748c3896e66e0490ec59b0529dacf3ae2310ab'
JOINT = HERE / 'cache/research/s04_joint_2020_r5/protocol.json'
JOINT_HASH = 'e0560ae49f8c112903ed622962f9c7546f61a1df8e843d094a56266213d80d88'
RAW = WORK / 'archive_root/.research_work/long_history'
RISK_INPUTS = WORK / 'hyp_risk/inputs'
MARKET_INPUTS = WORK / 'round4_market/inputs'
RELEASES = WORK / 'hyp_accounts/inputs/trade_dates.csv'


def sha(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def overlays(archive):
    v = archive['pvh_cases']['2020-03-19']['actions']
    fortive = archive['ftv_evidence']
    actions = [{**fortive, 'payable': fortive['pay_date'], 'issuer': fortive['issuer_notice'],
                'status': 'fortive_confirmed_issuer_dividend'}, *v['actions']]
    return {'actions': actions}


def make_windows(router, archive, signals, data_root=WORK / 'archive_root', risk_inputs=RISK_INPUTS):
    old, _, old_signals, eligible, sessions, prices = router.h32.read_data(data_root, risk_inputs)
    assert archive['roster_by_signal'] == old['roster_by_signal']
    assert [str(day) for day in signals] == old_signals[:len(signals)]
    wide = prices.pivot(index='date', columns='ticker', values='adj_close')
    vendors = prices.pivot(index='date', columns='ticker', values='source')
    windows = {}
    for day in signals:
        when = pd.Timestamp(day)
        past = sessions[sessions <= when][-253:]
        roster = eligible.loc[eligible.signal_date.eq(when) & eligible.first_session.le(past[0])].sort_values('security_id')
        bars = wide.reindex(index=past, columns=roster.provider_ticker)
        available = bars.notna().all() & vendors.reindex(index=past, columns=bars.columns).nunique().eq(1)
        roster = roster[roster.provider_ticker.isin(bars.columns[available])]
        assert len(roster) == archive['roster_by_signal'][str(day)]
        windows[day] = tuple(roster.security_id), bars.loc[:, roster.provider_ticker].to_numpy()
    return windows, {date.fromisoformat(day): i for i, day in enumerate(old_signals)}


def fixed_targets(book, signals):
    targets = {}
    for day in signals:
        row = book['decisions'][str(day)]
        targets[day] = row['target_weight_after_gate']
        if str(row['status']).endswith('_reduce_only'):
            assert not targets[day]
    return targets


def feedback_indices(inputs, runs, logs, mode, common_days=None):
    base, treated = logs['original'], logs[mode]
    fills = {name: {} for name in ('original', mode)}
    for name in fills:
        for day, *row in runs[name][0][2]:
            fills[name].setdefault(day, []).append(row)
    changed = []
    for day, initial in base.items():
        variant = treated.get(day)
        if variant is None or initial['original_packet'] == variant['original_packet']:
            continue
        trade = pd.Timestamp(inputs[2][day].next_scheduled_session.iloc[0]).date()
        if common_days is not None and (day not in common_days or trade not in common_days):
            continue
        changed.append({'signal_date': str(day), 'execution_date': str(trade),
                        'held_inventory_changed': initial['held'] != variant['held'],
                        'original_proposal_num_orders': len(initial['original_packet']),
                        'treated_live_proposal_num_orders': len(variant['original_packet']),
                        'executions_differ': fills['original'].get(trade, []) != fills[mode].get(trade, []),
                        'treated_fills': len(fills[mode].get(trade, [])),
                        'original_fills': len(fills['original'].get(trade, []))})
    return changed


def first_divergence(inputs, logs, mode, common_days):
    for day, base in logs['original'].items():
        alternative = logs[mode].get(day)
        if alternative is None or base['placed_packet'] == alternative['placed_packet']:
            continue
        trade = pd.Timestamp(inputs[2][day].next_scheduled_session.iloc[0]).date()
        if day in common_days and trade in common_days:
            return {'signal_date': str(day), 'execution_date': str(trade),
                    'starting_account_equal': all(base[k] == alternative[k] for k in ('held', 'settled_cash', 'nav'))}
    return None


def perturbation(inputs, settings, method, targets, mode, router, law, modules, run, log):
    first = next(iter(run[0][2]), None)
    if first is None:
        return {'filled_trade_available': False}
    when, issue, *_ = first
    altered, alt_log = run_fixed(
        inputs, settings, method, targets, module_set=modules, mode=mode, router=router,
        law_by_date=law, mutation=(when, issue),
    )
    assert {day: packet for day, packet in log.items() if day < when} == {
        day: packet for day, packet in alt_log.items() if day < when}
    cutoff = max(day for day in inputs[3] if day < when)
    assert archive_fields(altered, cutoff) == archive_fields(run, cutoff)
    assert first not in altered[0][2]
    return {'filled_trade_available': True, 'day': str(when), 'issue': issue, 'previous_packet_unchanged': True,
            'previous_ledger_unchanged': True, 'original_fill_disappeared': True}


def run(*, baseline_only=False, repository=REPOSITORY, data_root=WORK / 'archive_root',
        risk_inputs=RISK_INPUTS, market_inputs=MARKET_INPUTS, trade_dates=RELEASES, year_end=ARCHIVE):
    native_settings = existing(repository / 'research/stages/s04/joint_2020_r5/protocol.json' if repository else None, JOINT)
    assert sha(year_end) == ARCHIVE_HASH and sha(native_settings) == JOINT_HASH
    archive = json.loads(gzip.decompress(year_end.read_bytes()))
    books = archive['pvh_cases']['2020-03-19']['methods']
    modules = fixture_modules(repository)
    raw = data_root / '.research_work/long_history'
    inputs, metrics = build(archive=raw / 'prices/johnbrick_prices.parquet',
                            halts=raw / 'universe/source/johnbrick_no_trade_days.csv', risk_inputs=risk_inputs,
                            market_inputs=market_inputs, trade_dates=trade_dates, overlay=overlays(archive),
                            instrument=modules[2].Instrument)
    settings = {**json.loads(native_settings.read_text()), 'first_session': str(FIRST.date()),
                'last_session': str(LAST.date()), 'last_signal': str(max(inputs[2]))}
    parity, baselines, target_tapes = {}, {}, {}
    for method in METHODS:
        targets = fixed_targets(books[method], inputs[2])
        native, _ = run_fixed(inputs, settings, method, targets, module_set=modules)
        try:
            parity[method] = archive_parity(native, books[method], LAST.date(), max(inputs[2]))
        except AssertionError as error:
            print(f'{method} archive mismatch: {error}', flush=True)
            path = HERE / f'debug_{method}.json'
            path.write_text(json.dumps(archive_fields(native), indent=2, default=str) + '\n')
            raise
        print(f'{method} archive exact parity: {parity[method]}', flush=True)
        target_tapes[method], baselines[method] = targets, native
    result = {'note': 'Historical reconstructed nominal tape with fixed archived target and reduce-only schedules.',
              'market_metrics': metrics, 'original_archive_exact_parity': parity}
    if baseline_only:
        return result
    router = risk_router(repository)
    windows, ordinal = make_windows(router, archive, inputs[2], data_root, risk_inputs)
    law = risk_laws(router, windows, ordinal)
    comparisons, reports = {}, {}
    for method in METHODS:
        runs, logs = {}, {}
        for mode in MODES:
            print(f'running {method}/{mode}', flush=True)
            runs[mode], logs[mode] = run_fixed(inputs, settings, method, target_tapes[method], module_set=modules,
                                              mode=mode, router=router, law_by_date=law)
        assert archive_parity(runs['original'], books[method], LAST.date(), max(inputs[2])) == parity[method]
        assert runs['original'] == baselines[method]
        comparisons[method] = runs, logs
    all_common = set.intersection(*[
        {row['date'] for row in run[2]}
        for runs, _ in comparisons.values() for run in runs.values()
    ])
    assert all_common
    for method, (runs, logs) in comparisons.items():
        feedback = {mode: feedback_indices(inputs, runs, logs, mode, all_common) for mode in MODES[1:]}
        divergence = {mode: first_divergence(inputs, logs, mode, all_common) for mode in MODES[1:]}
        perturbations = {mode: perturbation(inputs, settings, method, target_tapes[method], mode, router,
                                            law, modules, runs[mode], logs[mode]) for mode in MODES}
        risks = {mode: {
            'signals': len(logs[mode]),
            'held_out_passes': sum(row['risk'].get('chosen_dispatch_validation', {}).get('passes', False)
                                   for row in logs[mode].values()),
            'missing_histories': sum(row['risk']['status'] == 'unsupported_history' for row in logs[mode].values()),
            'no_design_ratio_passes': sum(row['risk']['status'] == 'no_design_size_passes'
                                          for row in logs[mode].values()),
        } for mode in MODES}
        reports[method] = {
            **matched_summary(runs, all_common), 'feedback': feedback, 'first_divergence': divergence,
            'next_close_negative_control': perturbations, 'held_out_risk': risks,
            'ledgers': {mode: archive_fields(run) for mode, run in runs.items()},
            'signal_packets': {mode: {str(day): row for day, row in log.items()} for mode, log in logs.items()},
        }
    input_paths = {
        'archived_optimization_and_execution': year_end,
        'johnbrick_raw_and_adjusted_bars': raw / 'prices/johnbrick_prices.parquet',
        'johnbrick_halts': raw / 'universe/source/johnbrick_no_trade_days.csv',
        'settlement_release_clock': trade_dates,
        'joint_settings': native_settings,
        **{name: risk_inputs / name for name in ('nominal_signal_marks.parquet', 'development_path_events.parquet',
                                                'sessions.csv', 'admissions.parquet', 'development_signal_windows.parquet')},
        **{name: market_inputs / name for name in ('daily_volume_matches.csv.gz', 'known_execution_halts.csv',
                                                  'dividend_corrections.parquet', 's04_nonterminal_bar_gaps.csv')},
    }
    return {**result, 'input_sha256': {label: sha(path) for label, path in input_paths.items()},
            'original_gate_reoptimized': False, 'settings': settings, 'outcomes': reports}


if __name__ == '__main__':
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--repository', type=Path, default=REPOSITORY)
    cli.add_argument('--root', type=Path, default=WORK / 'archive_root',
                     help='Data root containing .research_work/long_history native archive inputs')
    cli.add_argument('--inputs', type=Path, default=RISK_INPUTS)
    cli.add_argument('--market-inputs', type=Path, default=MARKET_INPUTS)
    cli.add_argument('--trade-dates', type=Path, default=RELEASES)
    cli.add_argument('--year-end', type=Path, default=ARCHIVE)
    cli.add_argument('--baseline-only', action='store_true')
    cli.add_argument('--check', action='store_true')
    cli.add_argument('--output', type=Path)
    cli.add_argument('--summary', type=Path, help='Save compact report without packet and daily ledgers')
    args = cli.parse_args()
    with threadpool_limits(limits=1), localcontext() as money:
        money.prec = 40
        output = run(baseline_only=args.baseline_only, repository=args.repository, data_root=args.root,
                     risk_inputs=args.inputs, market_inputs=args.market_inputs, trade_dates=args.trade_dates,
                     year_end=args.year_end)
    path = args.output or HERE / ('historical_baseline.json' if args.baseline_only else 'historical_result.json')
    def save(destination, values):
        payload = (json.dumps(values, indent=2, default=str, allow_nan=False) + '\n').encode()
        if destination.suffix == '.gz':
            payload = gzip.compress(payload, mtime=0)
        if args.check:
            assert destination.read_bytes() == payload, destination
        else:
            destination.write_bytes(payload)

    save(path, output)
    if args.summary:
        compact = output.copy()
        if 'outcomes' in output:
            compact['outcomes'] = {
                method: {label: value for label, value in row.items() if label not in {'ledgers', 'signal_packets'}}
                for method, row in output['outcomes'].items()
            }
        save(args.summary, compact)
    print(path, flush=True)
