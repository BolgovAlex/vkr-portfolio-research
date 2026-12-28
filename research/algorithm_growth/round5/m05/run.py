"""Recompute native M03 targets and risk gates on the reconciled H44 calendar."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from native_gate import PINS, native


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
DEFAULT_CODE_ROOT = HERE.parents[3] if HERE.parent.name == 'round5' else None


def find(*candidates):
    for path in candidates:
        if path is not None and path.exists():
            return path
    raise FileNotFoundError(str(candidates))


def round4_folder(name):
    return find(WORK.parent / f'round4/{name}', WORK / f'round4_{name}')


def git_file(repo, relative, fallback):
    return find(repo / relative if repo else None, fallback)


def sha(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def arguments():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=DEFAULT_CODE_ROOT)
    parser.add_argument('--root', type=Path, default=WORK / 'archive_root')
    parser.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    parser.add_argument('--market-inputs', type=Path)
    parser.add_argument('--trade-dates', type=Path)
    parser.add_argument('--year-end', type=Path)
    parser.add_argument('--output', type=Path, default=HERE / 'result.json.gz')
    parser.add_argument('--summary', type=Path, default=HERE / 'summary.json')
    parser.add_argument('--check', action='store_true')
    return parser.parse_args()


def references(args):
    folders = {name: round4_folder(name) for name in ('replay', 'market', 'route', 'joint', 'robust', 'comparators')}
    sys.path[:0] = [str(path.resolve()) for path in folders.values()]
    import harness
    import historical
    import reconstruct
    from joint_router import JointRiskRouter
    from bench import StaticRouter

    replay = folders['replay']
    book_path = args.year_end or git_file(args.root, 'research/completion/m03_wide_development/year_end.json.gz',
                                          historical.ARCHIVE)
    settings_path = git_file(args.repository, 'research/stages/s04/joint_2020_r5/protocol.json', historical.JOINT)
    settlement = args.trade_dates or git_file(args.root, 'research/stages/s04/next/trade_dates.csv', historical.RELEASES)
    market_files = args.market_inputs or folders['market'] / 'inputs'
    raw = args.root / '.research_work/long_history/prices/johnbrick_prices.parquet'
    halt_flags = args.root / '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'
    assert sha(book_path) == historical.ARCHIVE_HASH and sha(settings_path) == historical.JOINT_HASH
    archive = json.loads(gzip.decompress(book_path.read_bytes()))
    modules = harness.fixture_modules(args.repository)
    tape, metrics = reconstruct.build(archive=raw, halts=halt_flags, risk_inputs=args.inputs,
                                      market_inputs=market_files, trade_dates=settlement,
                                      overlay=historical.overlays(archive), instrument=modules[2].Instrument)
    start, end = reconstruct.FIRST.date(), reconstruct.LAST.date()
    settings = {**json.loads(settings_path.read_text()), 'first_session': str(start),
                'last_session': str(end), 'last_signal': str(max(tape[2]))}
    standard = harness.risk_router(args.repository)
    joint = JointRiskRouter(h43=Path(standard.h43.__file__), h38=Path(standard.h38.__file__),
                            h32=Path(standard.h32.__file__), robust=folders['robust'])
    values = {
        'archive': book_path, 'settings': settings_path, 'settlement_dates': settlement, 'price_archive': raw,
        'halt_flags': halt_flags, 'reconstruction': folders['market'] / 'reconstruct.py',
        'h44_harness': replay / 'harness.py', 'h44_driver': replay / 'historical.py',
        'h48_router': folders['joint'] / 'joint_router.py', 'h49_fixed_router': folders['comparators'] / 'bench.py',
        'h45_law': folders['robust'] / 'run.py', 'h45_protocol': folders['robust'] / 'protocol.json',
        'h43_router': Path(standard.h43.__file__), 'h38_dispatch': Path(standard.h38.__file__),
        'risk_h32': Path(standard.h32.__file__), 'h44_route': folders['route'] / 'route.py',
        'protocol': HERE / 'protocol.json', 'native_loader': HERE / 'native_gate.py', 'driver': Path(__file__),
        **{name: args.inputs / name for name in ('admissions.parquet', 'development_signal_windows.parquet',
                                                  'nominal_signal_marks.parquet', 'development_path_events.parquet',
                                                  'sessions.csv')},
        **{name: market_files / name for name in ('daily_volume_matches.csv.gz', 'known_execution_halts.csv',
                                                    'dividend_corrections.parquet', 's04_nonterminal_bar_gaps.csv')}
    }
    return harness, historical, archive, tape, metrics, settings, modules, standard, joint, StaticRouter(standard), values


def parity(run, archived, harness, cutoff, last_signal):
    expected_changes = {}
    for field, rows in harness.archive_fields(run[:3], cutoff).items():
        is_daily = field == 'daily_common'
        day = lambda row: row['date'] if is_daily else row[0]
        dated = str(last_signal if field == 'orders_common' else cutoff)
        original = [row for row in archived[field] if day(row) <= dated]
        def comparable(row):
            if field == 'orders_common':
                return row[0], [(name, D(qty), D(price)) for name, qty, price in row[1]]
            if field == 'fills_common':
                return row[:2], tuple(map(D, row[2:]))
            return {key: D(val) if isinstance(val, str) and key != 'date' else val for key, val in row.items()}
        match = sum(comparable(a) == comparable(b) for a, b in zip(rows, original))
        precision = sum(a == b for a, b in zip(rows, original))
        first_difference = next((day(a) for a, b in zip(rows, original) if comparable(a) != comparable(b)), None)
        expected_changes[field] = {'restored_rows': len(rows), 'expected_rows': len(original),
                                   'numeric_exact_rows': match, 'string_exact_rows': precision,
                                   'first_mismatch': first_difference}
    expected_changes['all_numeric_exact'] = all(row['restored_rows'] == row['expected_rows'] == row['numeric_exact_rows']
                                                for row in expected_changes.values())
    return expected_changes


def compare_gates(decisions, reference):
    keys = list(decisions)
    max_diff = D(0)
    differences = []
    for day in keys:
        weights, audit = decisions[day]
        prior = reference[str(day)]
        prior_values = {k: D(v) for k, v in prior['target_weight_after_gate'].items()}
        differences.append({'date': str(day), 'status': audit['status'], 'reference_status': prior['status'],
                            'size': audit['submitted_fraction'], 'reference_size': prior['submitted_fraction'],
                            'indices_equal': audit['selection_draws_sha256'] == prior['selection_draws_sha256']})
        for issue in prior_values.keys() | weights.keys():
            max_diff = max(max_diff, abs(weights.get(issue, D(0)) - prior_values.get(issue, D(0))))
    return {'signals': differences, 'maximum_absolute_target_weight_difference': str(max_diff)}


def summarize(runs, logs, common, archive_traces, methods, harness, historical, tape):
    result = {}
    for method in methods:
        outcomes = {}
        baseline = D(str(next(row['nav_usd'] for row in runs[method]['original'][2] if row['date'] == max(common))))
        for mode, run in runs[method].items():
            trace, accounting, daily, decisions = run
            risk = logs[method][mode]
            day_values = {row['date']: row for row in daily}
            common_values = [day_values[day] for day in sorted(common)]
            gated = {str(day): {key: row[1][key] for key in ('status', 'submitted_fraction', 'raw_equity_fraction',
                                                           'selection_draws_sha256', 'before_trade_risk')}
                     for day, row in decisions.items()}
            terminal = common_values[-1]['nav_usd']
            matched_fills = [row for row in trace[2] if row[0] in common]
            outcomes[mode] = {
                'terminal_nav_usd': str(terminal), 'terminal_delta_vs_original_usd': str(terminal - baseline),
                'drawdown': str(max(row['drawdown'] for row in common_values)),
                'average_daily_marked_equity_fraction':
                    str(sum(row['marked_positions_usd'] / row['nav_usd'] for row in common_values) / len(common_values)),
                'traded_notional_usd': str(sum(abs(qty * value) for _, _, qty, value, _ in matched_fills)),
                'fees_usd': str(sum(fee for *_, fee in matched_fills)), 'fills': len(matched_fills),
                'native_gate_status_counts': dict(Counter(row['status'] for row in gated.values())),
                'independent_daily_nav_max_error_usd': accounting['maximum_nav_error_usd'], 'stop': trace[0]['unknown'],
                'live_gate_differences_vs_baseline': [day for day, row in gated.items()
                    if row['status'] != runs[method]['original'][3][date.fromisoformat(day)][1]['status']
                    or row['submitted_fraction'] != runs[method]['original'][3][date.fromisoformat(day)][1]['submitted_fraction']],
                'feedback': historical.feedback_indices(tape, runs[method], logs[method], mode, common)
                    if mode != 'original' else [],
                'ledger': harness.archive_fields(run[:3]),
                'signals': gated,
                'dispatch_audit': {str(day): row for day, row in risk.items()},
            }
        result[method] = {**archive_traces[method], 'arms': outcomes}
    return result


def replay(args):
    harness, historical, archive, tape, coverage, settings, modules, standard, joint, fixed, sources = references(args)
    origin = date.fromisoformat(settings['first_session'])
    end = date.fromisoformat(settings['last_session'])
    gate, config, rule, gate_plan = native(args.repository, harness, modules, origin)
    profile = config['profiles']['moderate']
    windows, ordinal = historical.make_windows(standard, archive, tape[2], args.root, args.inputs)
    joint_laws = harness.risk_laws(joint, windows, ordinal)
    methods = tuple(harness.METHODS)
    modes = ('original', '0.25', '0.50', '0.75', 'joint_h45')
    runs, logs, archived_checks = {}, {}, {}
    seeds = {day: gate_plan['evaluation_seed'] + 100 * ordinal[day] for day in tape[2]}
    with TemporaryDirectory() as temp:
        cache = {}

        @lru_cache(maxsize=1)
        def design_at(day):
            if day not in cache:
                print(f'Design {day} on {len(windows[day][0])} dated issues', flush=True)
                design = gate.design_for(windows[day], rule, config, gate_plan['selection_seed'] + ordinal[day])
                path = Path(temp) / f'{day}.npy'
                np.save(path, design[-2])
                cache[day] = (*design[:-2], path, design[-1])
            entry = cache[day]
            return (*entry[:-2], np.load(entry[-2], mmap_mode='r'), entry[-1])

        def execute(method, mode, inputs):
            engine, verifier, *_ = modules
            router = joint if mode == 'joint_h45' else (standard if mode == 'original' else fixed)
            law = joint_laws if mode == 'joint_h45' else lambda day: None
            with harness.order_policy(engine, verifier, method=method, mode=mode, router=router,
                                      law_by_date=law) as audit:
                run = gate.ledger_case(method, inputs, settings, design_at, seeds.__getitem__, gate_plan['grid'],
                                       config, profile)
            return run, audit

        for method in methods:
            baseline, packets = execute(method, 'original', tape)
            runs[method], logs[method] = {'original': baseline}, {'original': packets}
            archive_method = archive['pvh_cases']['2020-03-19']['methods'][method]
            checks = parity(baseline, archive_method, harness, end, max(tape[2]))
            archived_checks[method] = {'archive_parity': checks, 'archive_gate_parity': compare_gates(baseline[3], archive_method['decisions'])}
            print(f'Unmodified {method} parity: {checks}', flush=True)
        for method in methods:
            for mode in modes[1:]:
                runs[method][mode], logs[method][mode] = execute(method, mode, tape)
                print(method, mode, runs[method][mode][0][0]['last_completed_session'], flush=True)
        first = runs['kelly']['joint_h45'][0][2][0]
        stamp, security = first[:2]
        adversarial = tape[0].copy()
        key = (harness.pd.Timestamp(stamp), security)
        adversarial.loc[key, 'nominal_close_candidate_usd'] = round(
            adversarial.loc[key, 'nominal_close_candidate_usd'] * 1.2, 2)
        mutation, mutated_log = execute('kelly', 'joint_h45', (adversarial, *tape[1:]))
        before = max(d for d in tape[3] if d < stamp)
        assert harness.archive_fields(mutation[:3], before) == harness.archive_fields(runs['kelly']['joint_h45'][:3], before)
        assert first not in mutation[0][2]
        def before_packets(audits):
            return {day: row for day, row in audits.items() if day < stamp}
        assert before_packets(mutated_log) == before_packets(logs['kelly']['joint_h45'])
    common = set.intersection(*({row['date'] for row in case[2]} for method in runs.values() for case in method.values()))
    results = summarize(runs, logs, common, archived_checks, methods, harness, historical, tape)
    print(f'Matched {len(common)} dates ({min(common)} through {max(common)})', flush=True)
    return {
        'id': 'M05-H53-native-target-and-gate-replay', 'profile': 'native_moderate',
        'common_marks': len(common), 'first': str(min(common)), 'last': str(max(common)),
        'market_reconstruction': coverage, 'archived_targets_used_for_orders': False,
        'archived_gate_status_used_for_orders': False, 'verified_schedule': {str(day): len(v[0]) for day, v in windows.items()},
        'paired_future_quote_test': {'date': str(stamp), 'issue': security, 'prior_equal': True, 'original_fill_removed': True},
        'native_git_objects': PINS, 'source_sha256': {key: sha(val) for key, val in sources.items()},
        'versions': {'numpy': np.__version__, 'scipy': __import__('scipy').__version__, 'pandas': harness.pd.__version__},
        'outcomes': results,
    }


def main():
    args = arguments()
    with threadpool_limits(limits=1), localcontext() as money:
        money.prec = 40
        report = replay(args)
    payload = (json.dumps(report, indent=2, default=str, allow_nan=False) + '\n').encode()
    compact = {**report, 'outcomes': {method: {**result, 'arms': {
        mode: {k: v for k, v in case.items() if k not in ('ledger', 'dispatch_audit', 'signals')}
        for mode, case in result['arms'].items()}}
        for method, result in report['outcomes'].items()}}
    summary = (json.dumps(compact, indent=2, default=str, allow_nan=False) + '\n').encode()
    payload = gzip.compress(payload, mtime=0) if args.output.suffix == '.gz' else payload
    for path, data in ((args.output, payload), (args.summary, summary)):
        if args.check:
            assert path.read_bytes() == data, path
        else:
            path.write_bytes(data)


if __name__ == '__main__':
    main()
