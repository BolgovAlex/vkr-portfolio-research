"""H50 dated fixed-target cash flows over the full 2020 nominal development tape."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D, localcontext
from hashlib import file_digest
from pathlib import Path
import gzip
import json
import sys

from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
LOCAL = HERE.parent
PUBLISHED = HERE.parent.name == 'round5'
GROWTH = HERE.parents[1] if PUBLISHED else LOCAL
ROUND4 = GROWTH / 'round4' if PUBLISHED else LOCAL
REPOSITORY = HERE.parents[3] if PUBLISHED else None


def round4(mapping, scratch):
    return ROUND4 / (mapping if PUBLISHED else scratch)


sys.path[:0] = [str(round4(name, scratch)) for name, scratch in (
    ('replay', 'round4_replay'), ('market', 'round4_market'), ('route', 'round4_route'),
    ('comparators', 'round4_comparators'), ('joint', 'round4_joint'))]
import harness
import historical
from bench import StaticRouter
from joint_router import JointRiskRouter
from route import RiskRouter
import late
import tape

JOINT = 'joint_h45'
MODES = ('original', 'static_25', 'static_50', 'static_75', JOINT)
FRACTIONS = {'static_25': '0.25', 'static_50': '0.50', 'static_75': '0.75'}
MID = date(2020, 6, 30)


def sha(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def load(path):
    content = path.read_bytes()
    return json.loads(gzip.decompress(content) if path.suffix == '.gz' else content)


def paths(args):
    repository = args.repository
    data_root = args.root
    root = data_root / '.research_work/long_history'
    scratch = lambda name: LOCAL / name
    repository_path = lambda name: repository / name if repository else None
    get = harness.existing
    prior_48 = round4('joint', 'round4_joint') / 'result.json.gz'
    prior_49 = round4('comparators', 'round4_comparators') / 'result.json'
    continuity = args.continuity or repository_path(tape.CONTINUITY) or scratch('round5_overlays/cache') / tape.CONTINUITY
    names = {name: continuity / name for name in tape.CONTINUITY_SHA}
    for name, distinct in tape.CONTINUITY_SHA.items():
        assert sha(names[name]) == distinct
    late_sources = late.pinned_sources(repository, args.late_sources or HERE, sha)
    markets = args.market_inputs or HERE / 'inputs'
    risk = args.risk_inputs or scratch('hyp_risk/inputs')
    return {'repository': repository, 'market': markets, 'risk': risk, 'data_root': data_root, 'continuity': names,
            'late_sources': late_sources, 'h48': prior_48, 'h49': prior_49,
            'book': args.book or get(repository_path('research/completion/m03_wide_development/year_end.json.gz'),
                                     scratch('evidence/year_end.json.gz')),
            'joint': args.settings or get(repository_path('research/stages/s04/joint_2020_r5/protocol.json'), historical.JOINT),
            'settlements': args.settlement_dates or get(repository_path('research/stages/s04/next/trade_dates.csv'), historical.RELEASES),
            'bars': root / 'prices/johnbrick_prices.parquet', 'halts': root / 'universe/source/johnbrick_no_trade_days.csv',
            'h43': get(repository_path('research/algorithm_growth/round3/routing/run.py'), scratch('round3_routing/run.py')),
            'h38': get(repository_path('research/algorithm_growth/round3/risk/run.py'), scratch('round3_risk/run.py')),
            'h32': get(repository_path('research/algorithm_growth/round2/risk/risk_h32.py'), scratch('round2/risk/risk_h32.py')),
            'robust': round4('robust', 'round4_robust')}


def market_inputs(inputs, book, modules, native):
    panel, features = tape.build(
        archive=inputs['bars'], halts=inputs['halts'], risk_inputs=inputs['risk'], market_inputs=inputs['market'],
        trade_dates=inputs['settlements'], overlay=historical.overlays(book), instrument=modules[2].Instrument,
    )
    continued, continuation = tape.continuation(panel, inputs['continuity'],
                                                  inputs['risk'] / 'nominal_signal_marks.parquet')
    raw = tape.read_panel(inputs['bars'], inputs['halts'], {'ROL'})
    live, rights = late.apply(continued, book, native, inputs['late_sources'], raw)
    return live, rights, {**features, **continuation, 'locked_instrument_ids': sorted(rights.locked_ids),
                          'native_valuation_only_rows': len(rights.valuation_only)}


def compact_unified(run, days):
    trace, independent, daily = run
    assert len(days) > 0
    daily = [row for row in daily if row['date'] in days]
    assert [row['date'] for row in daily] == sorted(days)
    fills = [row for row in trace[2] if row[0] in days]
    peak = daily[0]['nav_usd']
    drawdown = D(0)
    for row in daily:
        nav = row['nav_usd']
        peak = max(peak, nav)
        drawdown = max(drawdown, 1 - nav / peak)
    return {'first_day': str(daily[0]['date']), 'last_day': str(daily[-1]['date']),
            'marks': len(daily), 'first_nav_usd': str(daily[0]['nav_usd']), 'terminal_nav_usd': str(daily[-1]['nav_usd']),
            'return': str(daily[-1]['nav_usd'] / daily[0]['nav_usd'] - 1), 'maximum_drawdown': str(drawdown),
            'average_daily_marked_equity_share': str(sum(row['marked_positions_usd'] / row['nav_usd'] for row in daily) / len(daily)),
            'fills': len(fills), 'fees_usd': str(sum(r[-1] for r in fills)),
            'turnover_usd': str(sum(abs(r[2]*r[3]) for r in fills)), 'own_tape_stop': trace[0]['unknown'],
            'independent_nav_error_usd': independent['maximum_nav_error_usd'],
            'final_locked_units': daily[-1].get('locked_economic_units', {}),
            'final_claims_usd': str(daily[-1]['dividend_receivables_usd'])}


def compare_first_half(method, runs, prior_h48, prior_h49):
    record = {}
    for key in ('original', 'static_75', JOINT):
        got = harness.archive_fields(runs[key], MID)
        expected = prior_h48['outcomes'][method]['ledgers'][key]
        # The archive contains spot June30 NAV and 6 submitted batches. The year run
        # also submits June30 for July1, outside this prefix control.
        got['orders_common'] = [row for row in got['orders_common'] if row[0] < str(MID)]
        for field, values in got.items():
            assert values == expected[field], (method, key, field)
        record[key] = {field: len(rows) for field, rows in got.items()}
    for key, frac in FRACTIONS.items():
        summary = prior_h49['outcomes'][method]['fixed_grid'][frac]
        daily = {row['date']: row for row in runs[key][2]}[MID]
        assert daily['nav_usd'] == D(summary['terminal_nav_usd'])
    return record


def locked_pfe_fixture(market, settings, modules, rights):
    targets = {day: None for day in market[2]}
    targets[date(2020,10,30)] = {late.PFE: D('.05')}
    targets[date(2020,11,30)] = {}
    run, _ = harness.run_fixed(market, settings, 'kelly', targets, module_set=modules, rights=rights)
    rows = {row['date']: row for row in run[2]}
    granted = D(rows[late.PFE_EX]['locked_economic_units'][late.VTRS])
    day, issuer, bought, px, fee = next(fill for fill in run[0][2] if fill[1] == late.PFE and fill[2] > 0)
    assert day < late.PFE_EX and granted == bought * D('.124079')
    assert rows[late.PFE_EX]['locked_economic_value_usd'] == granted * D('16.34')
    assert all(key != late.VTRS for _, _, packet in run[0][1] for key, *_ in packet)
    assert all(issuer != late.VTRS for _, issuer, *_ in run[0][2])
    assert run[0][0]['unknown'] is None and len(rows) == 254
    return {'purpose': 'technical accounting probe, forced positive PFE target',
            'parent_shares': str(bought), 'entitlement_units': str(granted), 'order_date': str(day),
            'grant_date': str(late.PFE_EX), 'grant_value_usd': str(rows[late.PFE_EX]['locked_economic_value_usd']),
            'locked_instrument_never_ordered_or_executed': True, 'daily_marks': len(rows)}


def run(args):
    resolved = paths(args)
    assert sha(resolved['book']) == historical.ARCHIVE_HASH and sha(resolved['joint']) == historical.JOINT_HASH
    book = load(resolved['book'])
    original = book['pvh_cases']['2020-03-19']['methods']
    modules = harness.fixture_modules(resolved['repository'])
    native = late.rights_module(modules, resolved['late_sources']['tools/s09/s04_economic_rights.py'])
    market, rights, market_audit = market_inputs(resolved, book, modules, native)
    settings = {**load(resolved['joint']), 'first_session': str(tape.FIRST.date()), 'last_session': str(tape.LAST.date()),
                'last_signal': str(max(market[2]))}
    archive_parity, baseline, targets = {}, {}, {}
    for method in harness.METHODS:
        targets[method] = historical.fixed_targets(original[method], market[2])
        baseline[method], _ = harness.run_fixed(market, settings, method, targets[method], module_set=modules, rights=rights)
        archive_parity[method] = harness.archive_parity(baseline[method], original[method], tape.LAST.date(), max(market[2]))
        assert baseline[method][0][0]['unknown'] is None
    print('Archive parity', archive_parity, flush=True)
    router_paths = {k: resolved[k] for k in ('h43', 'h38', 'h32')}
    standard = RiskRouter(**router_paths)
    joint = JointRiskRouter(**router_paths, robust=resolved['robust'])
    static = StaticRouter(standard)
    windows, ordinal = historical.make_windows(standard, book, market[2], resolved['data_root'], resolved['risk'])
    law = harness.risk_laws(joint, windows, ordinal)
    paths_all, audits = {}, {}
    for method in harness.METHODS:
        runs, audit = {'original': baseline[method]}, {}
        for mode in MODES[1:]:
            chooser = joint if mode == JOINT else static
            label = mode if mode == JOINT else FRACTIONS[mode]
            print(method, mode, flush=True)
            runs[mode], audit[mode] = harness.run_fixed(market, settings, method, targets[method], module_set=modules,
                mode=label, router=chooser, law_by_date=law if mode == JOINT else (lambda day: None), rights=rights)
        paths_all[method], audits[method] = runs, audit
    all_days = [set(row['date'] for row in run[2]) for paths in paths_all.values() for run in paths.values()]
    common = set.intersection(*all_days)
    first_half = {day for day in common if day <= MID}
    second_half = {day for day in common if day >= MID}
    h48, h49 = load(resolved['h48']), load(resolved['h49'])
    results = {}
    exit_keys = {tuple(item) for item in market_audit['documented_exit_keys']}
    for m, arms in paths_all.items():
        ledgers = {mode: harness.archive_fields(run) for mode, run in arms.items()}
        assert all(D(quantity) < 0 for ledger in ledgers.values()
                   for day, key, quantity, _, _ in ledger['fills_common'] if (day, key) in exit_keys)
        results[m] = {
            'first_half_exact_parity_h48': compare_first_half(m, arms, h48, h49),
            'arms': {mode: {'full_common': compact_unified(run, common), 'first_half': compact_unified(run, first_half),
                            'second_half_from_june_close': compact_unified(run, second_half)}
                     for mode, run in arms.items()},
            'ledgers_by_mode': ledgers,
            'joint_signal_risk': {str(day): data['risk'] for day, data in audits[m][JOINT].items()},
        }
    probe = locked_pfe_fixture(market, settings, modules, rights)
    evidence = {name: resolved[name] for name in ('book','joint','settlements','bars','halts','h48','h49','h43','h38','h32')}
    evidence.update(resolved['continuity'])
    evidence.update(resolved['late_sources'])
    evidence.update({name: resolved['risk'] / name for name in ('nominal_signal_marks.parquet', 'development_path_events.parquet', 'sessions.csv')})
    evidence.update({name: resolved['market'] / name for name in ('daily_volume_matches.csv.gz','known_execution_halts.csv','dividend_corrections.parquet','s04_nonterminal_bar_gaps.csv')})
    evidence.update({name: HERE / name for name in ('run.py','tape.py','late.py','protocol.json')})
    return {'study': 'H50', 'archive_parity': archive_parity, 'matched_dates': len(common),
            'final_matched_date': str(max(common)), 'source_sha256': {label: sha(path) for label, path in evidence.items()},
            'mark_calendar': market_audit, 'methods': results, 'locked_pfe_fixture': probe}


def cli():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--repository', type=Path, default=REPOSITORY)
    p.add_argument('--root', type=Path, default=LOCAL/'archive_root')
    for flag in ('risk-inputs','market-inputs','book','settings','settlement-dates','continuity','late-sources'):
        p.add_argument(f'--{flag}', type=Path)
    p.add_argument('--output', type=Path, default=HERE/'result.json.gz')
    p.add_argument('--summary', type=Path, default=HERE/'summary.json')
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    with localcontext() as currency, threadpool_limits(limits=1):
        currency.prec = 40
        data = run(args)
    compact = {**data, 'methods': {m: {key: value for key, value in record.items()
                                       if key not in ('ledgers_by_mode','joint_signal_risk')}
                                   for m, record in data['methods'].items()}}
    for file, json_value in ((args.output,data),(args.summary,compact)):
        encoded = (json.dumps(json_value, indent=2, default=str, allow_nan=False) + '\n').encode()
        payload = gzip.compress(encoded, mtime=0) if file.suffix == '.gz' else encoded
        if args.check:
            assert file.read_bytes() == payload
        else:
            file.write_bytes(payload)
    print(data['matched_dates'],data['final_matched_date'],flush=True)


if __name__ == '__main__':
    cli()
