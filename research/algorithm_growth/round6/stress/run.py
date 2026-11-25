"""Paired execution-access stresses on the pinned H53 native full-year tape."""

from __future__ import annotations

from argparse import ArgumentParser
from contextlib import ExitStack
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
STOP = date(2020, 12, 30)


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def json_file(path):
    payload = path.read_bytes()
    if path.suffix == '.gz':
        payload = gzip.decompress(payload)
    return json.loads(payload)


def save(path, obj):
    payload = (json.dumps(obj, indent=2, default=str, allow_nan=False) + '\n').encode()
    if path.suffix == '.gz':
        payload = gzip.compress(payload, mtime=0)
    temp = path.with_name(path.name + '.new')
    temp.write_bytes(payload)
    temp.replace(path)


def mutation(scenario, tape, scheduled):
    dates = {scheduled[index - 1] for index in scenario['ordinals']}
    halts, eligibility = set(tape[6]), set(tape[7])
    possible = {key for key in eligibility - halts if key[0] in dates}
    if scenario['fraction'] == '0.20':
        salt = scenario['salt']
        denied = {pair for pair in possible
                  if int.from_bytes(sha256(f'{salt}:{pair[1]}'.encode()).digest(), 'big') % 5 == 0}
    else:
        denied = possible
    assert not denied & halts
    return (*tape[:7], eligibility - denied, *tape[8:]), denied


def prefix(harness, baseline, changed, cutoff, denied):
    base = harness.archive_fields(baseline[:3], cutoff)
    other = harness.archive_fields(changed[:3], cutoff)
    assert base == other, ('pre-treatment mismatch', cutoff)
    fills = changed[0][2]
    assert not any((day, iid) in denied for day, iid, *_ in fills)


def compare_at_first_day(baseline, altered, current, denied, signal_for):
    if not denied:
        return None
    first = min(day for day, _ in denied)
    if first not in current:
        return None
    ordered = next((packet for day, _, packet in altered[0][1] if day == signal_for[first]), ())
    foregone = [row for row in baseline[0][2] if row[0] == first and row[:2] in denied]
    matched_orders = [row for row in ordered if (first, row[0]) in denied]
    return {
        'date': str(first), 'blocked_orders': len(matched_orders),
        'blocked_buy_orders': sum(q > 0 for _, q, *_ in matched_orders),
        'blocked_sell_orders': sum(q < 0 for _, q, *_ in matched_orders),
        'foregone_baseline_fills': len(foregone),
        'foregone_baseline_notional_usd': str(sum(abs(qty) * price for _, _, qty, price, _ in foregone)),
    }


def metrics(run, limit):
    result, _, daily = run[:3]
    origins = [row for row in daily if row['date'] <= STOP]
    start = origins[0]['nav_usd']
    peak = start
    draw = D(0)
    for value in origins:
        nav = value['nav_usd']
        peak = max(peak, nav)
        draw = max(draw, D(1) - nav / peak)
    fills = [row for row in result[2] if row[0] <= STOP]
    end, count = origins[-1]['nav_usd'], len(origins)
    annual = (start - end) / start if origins[-1]['date'] == STOP else None
    assert annual is None or count == 253
    return {
        'last': str(origins[-1]['date']), 'marks': count, 'first_stop': result[0]['unknown'],
        'terminal_nav_usd': str(end) if annual is not None else None,
        'observed_term_loss': str(annual) if annual is not None else None,
        'observed_term_breach': annual > limit if annual is not None else None,
        'worst_loss_from_opening': str((start - min(x['nav_usd'] for x in origins)) / start),
        'maximum_drawdown': str(draw),
        'fills': len(fills), 'fee_usd': str(sum(x[-1] for x in fills)),
        'turnover_usd': str(sum(abs(q) * p for _, _, q, p, _ in fills)),
    }


def profile_outcomes(args, protocol, h53, gate, cfg, rule, plan, tape, settings, modules,
                     harness, archive, windows, ordinal, raw_sources, cache_dir):
    scheduled = [harness.pd.Timestamp(frame.next_scheduled_session.iloc[0]).date()
                 for _, frame in sorted(tape[2].items())]
    assert len(scheduled) == len(set(scheduled)) == 12
    signal_for = dict(zip(scheduled, sorted(tape[2]), strict=True))
    seeds = {day: plan['evaluation_seed'] + 100 * ordinal[day] for day in tape[2]}
    if 'conservative' in args.profile and args.strict_reference is None:
        raise ValueError('Conservative replay requires the published strict original trace')
    strict = json_file(args.strict_reference) if args.strict_reference else None
    masks = {k: mutation(opts, tape, scheduled) for k, opts in protocol['scenarios'].items()}
    source_hashes = {key: sha(path) for key, path in raw_sources.items()}
    source_hashes['stress_protocol'] = sha(HERE / 'protocol.json')
    source_hashes['stress_runner'] = sha(Path(__file__))
    if args.strict_reference:
        source_hashes['strict_reference'] = sha(args.strict_reference)
    prepared = {}
    repairs = []
    allocator = gate.replay.allocation
    solve = allocator.solve_allocation
    minimize = allocator.minimize

    def tighter(*values, **options):
        if options.get('method') == 'SLSQP':
            options = {**options, 'options': {**options['options'], 'ftol': 1e-14}}
        return minimize(*values, **options)

    @lru_cache(maxsize=1)
    def design(day):
        if day not in prepared:
            print(f'Численный расчет состава {day} / {len(windows[day][0])}', flush=True)

            def certified(method, *values, **options):
                solution = solve(method, *values, **options)
                if solution.success or solution.optimality_gap is None:
                    return solution
                initial_gap = solution.optimality_gap
                with patch.object(allocator, 'minimize', tighter):
                    solution = solve(method, *values, **options)
                repairs.append({'date': str(day), 'allocator': method, 'original_gap': initial_gap,
                                'new_gap': solution.optimality_gap, 'success': solution.success})
                print('Повтор численного сертификата', repairs[-1], flush=True)
                return solution

            with patch.object(allocator, 'solve_allocation', certified):
                output = gate.design_for(windows[day], rule, cfg, plan['selection_seed'] + ordinal[day])
            filename = cache_dir / f'{day}.npy'
            np.save(filename, output[-2])
            prepared[day] = (*output[:-2], filename, output[-1])
        item = prepared[day]
        return (*item[:-2], np.load(item[-2], mmap_mode='r'), item[-1])

    rows, ledgers = {}, {}
    checkpoint = {
        'study': protocol['id'], 'source_sha256': source_hashes,
        'setup': {key: {'selected_execution_dates': [str(scheduled[i-1]) for i in v['ordinals']],
                        'denied_rows': [[str(day), issue] for day, issue in sorted(masks[key][1])]}
                  for key, v in protocol['scenarios'].items()},
        'outcomes': rows, 'traces': ledgers, 'numerical_repairs': repairs,
    }
    for profile in protocol['profiles']:
        if profile not in args.profile:
            continue
        level = cfg['profiles'][profile]
        limit = D(str(level['annual_loss_limit']))
        for method in protocol['methods']:
            method_id = f'{profile}/{method}'
            reports, traces = {}, {}
            rows[method_id], ledgers[method_id] = reports, traces
            baseline = None
            for case, (replayed_tape, denied) in masks.items():
                run = gate.ledger_case(method, replayed_tape, settings, design, seeds.__getitem__,
                                       plan['grid'], cfg, level)
                trace = harness.archive_fields(run[:3], STOP)
                decision_records = run[3]
                amounts = metrics(run, limit)
                close = run[2][-1]['date']
                if case == 'original':
                    baseline = run
                    if profile == 'moderate':
                        book = archive['pvh_cases']['2020-03-19']['methods'][method]
                        match = h53.parity(run, book, harness, close, max(tape[2]))
                        assert match['all_numeric_exact'], match
                        amounts['archive_match'] = match
                    elif strict is not None:
                        known = strict['methods'][method]['control']
                        assert D(known['terminal_nav_usd']) == D(amounts['terminal_nav_usd'])
                        assert known['fills'] == amounts['fills']
                        assert D(known['fees_usd']) == D(amounts['fee_usd'])
                        book = strict['traces']['control'][method]
                        match = h53.parity(run, book, harness, STOP, max(tape[2]))
                        assert match['all_numeric_exact'], match
                        amounts['archive_match'] = match
                else:
                    first = min(day for day, _ in denied)
                    before = max(day for day in tape[3] if day < first)
                    prefix(harness, baseline, run, before, denied)
                    amounts['first_affected'] = compare_at_first_day(
                        baseline, run, {x['date'] for x in run[2]}, denied, signal_for)
                    original_status = baseline[3]
                    amounts['changed_gate_decisions'] = [
                        str(day) for day, snap in decision_records.items() if day >= first and day in original_status
                        and (snap[1]['status'], snap[1]['submitted_fraction']) !=
                            (original_status[day][1]['status'], original_status[day][1]['submitted_fraction'])]
                    reference = reports['original']['terminal_nav_usd']
                    if amounts['terminal_nav_usd'] is not None and reference is not None:
                        amounts['delta_vs_original_usd'] = str(D(amounts['terminal_nav_usd']) - D(reference))
                reports[case] = amounts
                traces[case] = trace
                save(args.checkpoint, checkpoint)
                print(method_id, case, amounts['last'], amounts['terminal_nav_usd'], flush=True)
    return checkpoint


def run(args):
    h53_folder = args.repository / 'research/algorithm_growth/round5/m05'
    sys.path.insert(0, str(h53_folder))
    import year

    h53 = year.h53
    data = year.load_h50(args.repository / 'research/algorithm_growth/round5/year')
    state = {}
    references = year.make_refs(args, data, h53.references, state)
    harness, historical, archive, tape, coverage, settings, modules, standard, _, _, files = references
    first = date.fromisoformat(settings['first_session'])
    gate, cfg, rule, plan = h53.native(args.repository, harness, modules, first)
    windows, ordinal = historical.make_windows(standard, archive, tape[2], args.root, args.inputs)
    plan_path = HERE / 'protocol.json'
    protocol = json_file(plan_path)
    with ExitStack() as scope, TemporaryDirectory(prefix='m05-h54-', dir=args.tmp) as tmp:
        scope.enter_context(patch.object(state['native_rights'], 'gate', gate))
        scope.enter_context(state['rights'].adapt())
        result = profile_outcomes(args, protocol, h53, gate, cfg, rule, plan, tape, settings, modules,
                                  harness, archive, windows, ordinal, files, Path(tmp))
    return {**result, 'market_coverage': coverage,
            'versions': {'numpy': np.__version__, 'pandas': harness.pd.__version__,
                         'scipy': __import__('scipy').__version__}}


def main():
    p = ArgumentParser(description=__doc__)
    for name in ('repository', 'root', 'inputs', 'market-inputs', 'trade-dates', 'year-end',
                 'continuity', 'late-sources', 'strict-reference', 'tmp'):
        p.add_argument('--' + name, type=Path, required=name in {'repository', 'root', 'inputs'})
    p.add_argument('--profile', choices=('moderate', 'conservative'), nargs='+',
                   default=['moderate', 'conservative'])
    p.add_argument('--checkpoint', type=Path, required=True)
    p.add_argument('--output', type=Path, default=HERE / 'result.json.gz')
    args = p.parse_args()
    with localcontext() as ctx, threadpool_limits(limits=1):
        ctx.prec = 40
        report = run(args)
    save(args.output, report)
    save(args.output.with_name('summary.json'), {k: v for k, v in report.items() if k != 'traces'})


if __name__ == '__main__':
    main()
