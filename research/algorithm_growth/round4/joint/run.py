"""Compare robust joint-law buy routing on the authentic H44 first-half account."""

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal as D, localcontext
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import sys

from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
MODE = 'joint_h45'


def first(path_list):
    return next((path for path in path_list if path.exists()), path_list[0])


def sibling(name, legacy_name):
    return first([WORK / name, WORK / legacy_name])


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def cli():
    config = ArgumentParser(description=__doc__)
    config.add_argument('--repo-root', type=Path, default=WORK / 'archive_root')
    config.add_argument('--replay-dir', type=Path, default=sibling('replay', 'round4_replay'))
    config.add_argument('--route-dir', type=Path, default=sibling('route', 'round4_route'))
    config.add_argument('--market-dir', type=Path, default=sibling('market', 'round4_market'))
    config.add_argument('--robust-dir', type=Path, default=sibling('robust', 'round4_robust'))
    config.add_argument('--h43', type=Path, default=first([WORK / 'round3_routing/run.py', WORK.parent / 'round3/routing/run.py']))
    config.add_argument('--h38', type=Path, default=first([WORK / 'round3_risk/run.py', WORK.parent / 'round3/risk/run.py']))
    config.add_argument('--h32', type=Path, default=first([WORK / 'round2/risk/risk_h32.py', WORK.parent / 'round2/risk/risk_h32.py']))
    config.add_argument('--risk-inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    config.add_argument('--market-inputs', type=Path)
    config.add_argument('--book', type=Path)
    config.add_argument('--settings', type=Path)
    config.add_argument('--settlement-dates', type=Path)
    config.add_argument('--raw-archive', type=Path)
    config.add_argument('--halt-flags', type=Path)
    config.add_argument('--output', type=Path, default=HERE / 'result.json.gz')
    config.add_argument('--summary', type=Path)
    config.add_argument('--check', action='store_true')
    return config.parse_args()


def extra_statistics(report, runs, common):
    for mode, run in runs.items():
        report['modes'][mode]['refusals_by_reason'] = run[0][0]['refusals']
    new = report['modes'][MODE]
    nav = D(new['terminal_nav_usd'])
    for mode in ('original', 'static_75', 'h43'):
        terminal = D(report['modes'][mode]['terminal_nav_usd'])
        new[f'delta_vs_{mode}_usd'] = str(nav - terminal)
        new[f'delta_vs_{mode}_bp'] = str((nav / terminal - 1) * 10000)
    assert report['marks'] == len(common)
    return report


def risk_report(log):
    statuses, validation, rescues, failures = Counter(), Counter(), [], []
    for day, row in log.items():
        audit = row['risk']
        statuses[audit['status']] += 1
        for law, outcomes in audit.get('validation_by_law', {}).items():
            validation[law] += int(outcomes['chosen_dispatch']['passes'])
            if audit['chosen_design_ratio'] is not None and not outcomes['chosen_dispatch']['passes']:
                failures.append({'signal': str(day), 'law': law, 'ratio': audit['chosen_design_ratio']})
        if audit.get('independent_validation_rescues_positive_reservation'):
            rescues.append({'signal': str(day), 'ratio': audit['chosen_design_ratio'],
                            'reserve_usd': audit['submitted_buy_reservation_usd']})
    return {'statuses': dict(statuses), 'passed_validation_by_law': dict(validation),
            'design_to_validation_failures': failures, 'same_state_conditional_rescues': rescues}


def run(args):
    sys.path[:0] = [str(p.resolve()) for p in (args.replay_dir, args.route_dir, args.market_dir)]
    import harness
    import historical
    import reconstruct
    from joint_router import JointRiskRouter
    from route import RiskRouter

    data_root = args.repo_root
    first_day, last_day = reconstruct.FIRST.date(), reconstruct.LAST.date()
    metadata = args.risk_inputs
    market_files = args.market_inputs or args.market_dir / 'inputs'
    book_path = args.book or first([data_root / 'research/completion/m03_wide_development/year_end.json.gz', historical.ARCHIVE])
    settings_path = args.settings or first([data_root / 'research/stages/s04/joint_2020_r5/protocol.json', historical.JOINT])
    settlement = args.settlement_dates or first([data_root / 'research/completion/m06_settlement_extension/trade_dates.csv', historical.RELEASES])
    raw = args.raw_archive or data_root / '.research_work/long_history/prices/johnbrick_prices.parquet'
    flags = args.halt_flags or data_root / '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'
    assert digest(book_path) == historical.ARCHIVE_HASH and digest(settings_path) == historical.JOINT_HASH
    archive = json.loads(gzip.decompress(book_path.read_bytes()))
    books = archive['pvh_cases']['2020-03-19']['methods']
    modules = harness.fixture_modules(data_root)
    inputs, coverage = reconstruct.build(archive=raw, halts=flags, risk_inputs=metadata, market_inputs=market_files,
                                         trade_dates=settlement, overlay=historical.overlays(archive),
                                         instrument=modules[2].Instrument)
    settings = {**json.loads(settings_path.read_text()), 'first_session': str(first_day),
                'last_session': str(last_day), 'last_signal': str(max(inputs[2]))}
    standard = RiskRouter(h43=args.h43, h38=args.h38, h32=args.h32)
    joint = JointRiskRouter(h43=args.h43, h38=args.h38, h32=args.h32, robust=args.robust_dir)
    windows, ordinal = historical.make_windows(standard, archive, inputs[2], data_root, metadata)
    laws_standard, laws_joint = (harness.risk_laws(router, windows, ordinal) for router in (standard, joint))
    parity, paths, signals, target_tapes = {}, {}, {}, {}
    for method in harness.METHODS:
        targets = target_tapes[method] = historical.fixed_targets(books[method], inputs[2])
        unhooked, _ = harness.run_fixed(inputs, settings, method, targets, module_set=modules)
        parity[method] = harness.archive_parity(unhooked, books[method], last_day, max(inputs[2]))
        paths[method], signals[method] = {}, {}
        for mode in (*harness.MODES, MODE):
            router, lookup = (joint, laws_joint) if mode == MODE else (standard, laws_standard)
            paths[method][mode], signals[method][mode] = harness.run_fixed(
                inputs, settings, method, targets, module_set=modules, mode=mode, router=router, law_by_date=lookup,
            )
        assert paths[method]['original'] == unhooked
        print(method, 'verified archive; four accounts complete', flush=True)

    common = set.intersection(*({row['date'] for row in path[2]} for runs in paths.values() for path in runs.values()))
    by_method = {}
    for method, arms in paths.items():
        log = signals[method]
        by_method[method] = {
            **extra_statistics(harness.matched_summary(arms, common), arms, common),
            'joint_risk': risk_report(log[MODE]),
            'joint_feedback': historical.feedback_indices(inputs, arms, log, MODE, common),
            'first_divergence': historical.first_divergence(inputs, log, MODE, common),
            'next_close_negative_control': historical.perturbation(
                inputs, settings, method, target_tapes[method], MODE, joint, laws_joint, modules, arms[MODE], log[MODE],
            ),
            'ledgers': {name: harness.archive_fields(path) for name, path in arms.items()},
            'signal_packets': {mode: {str(day): row for day, row in packet.items()} for mode, packet in log.items()},
        }

    rerouted = sum(row['executions_differ'] for method in by_method.values() for row in method['joint_feedback'])
    source_files = {'archive': book_path, 'settings': settings_path, 'settlement_dates': settlement,
                    'price_archive': raw, 'halt_flags': flags, 'sizing': HERE / 'joint_router.py', 'runner': Path(__file__),
                    'h45_code': args.robust_dir / 'run.py', 'h45_protocol': args.robust_dir / 'protocol.json',
                    'h48_protocol': HERE / 'protocol.json', 'historical_driver': args.replay_dir / 'historical.py',
                    'harness': args.replay_dir / 'harness.py', 'market_reconstruction': args.market_dir / 'reconstruct.py',
                    'h43': args.h43, 'h38': args.h38, 'h32': args.h32, 'route': args.route_dir / 'route.py',
                    **{name: metadata / name for name in ('nominal_signal_marks.parquet',
                                                          'development_path_events.parquet', 'sessions.csv')},
                    **{name: market_files / name for name in ('daily_volume_matches.csv.gz', 'known_execution_halts.csv',
                                                              'dividend_corrections.parquet', 's04_nonterminal_bar_gaps.csv')}}
    return {
        'study': 'H48', 'original_archive_exact_parity': parity, 'market_tape': coverage,
        'settings': settings, 'common_daily_marks': len(common), 'same_fixed_archived_target_schedule': True,
        'recomputed_proposals_with_different_actual_executions': rerouted,
        'primary_intervention_feedback_met': rerouted >= 2, 'outcomes': by_method,
        'source_sha256': {name: digest(path) for name, path in source_files.items()},
    }


def main():
    args = cli()
    with threadpool_limits(limits=1), localcontext() as currency:
        currency.prec = 40
        report = run(args)
    payload = (json.dumps(report, indent=2, default=str, allow_nan=False) + '\n').encode()
    if args.output.suffix == '.gz':
        payload = gzip.compress(payload, mtime=0)
    compact = {**report, 'outcomes': {
        method: {name: value for name, value in case.items() if name not in ('ledgers', 'signal_packets')}
        for method, case in report['outcomes'].items()
    }}
    summary = (json.dumps(compact, indent=2, default=str, allow_nan=False) + '\n').encode()
    for path, data in ((args.output, payload), (args.summary or args.output.with_name('summary.json'), summary)):
        if args.check:
            assert path.read_bytes() == data, path
        else:
            path.write_bytes(data)
    for method, result in report['outcomes'].items():
        print(method, {mode: row['terminal_nav_usd'] for mode, row in result['modes'].items()},
              result['joint_risk'], flush=True)


if __name__ == '__main__':
    main()
