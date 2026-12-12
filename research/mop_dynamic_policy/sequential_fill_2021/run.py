"""Check native controls, physical prefixes and the fixed sequential grid."""
import argparse
from datetime import date
from decimal import Decimal as D
import gzip
from itertools import combinations
import json

import pandas as pd

from . import audit
from .baseline import END, LIMIT, baseline, packed, persist, prefix_check, replay, verify
from .execution import execution_model
from .inputs import A, BLEND, HERE, PAIR, encode, fixed, load, read, sha

PRICE = fixed.price_study.PRICE
NATIVE_SHA = 'ae3828dbd0967c924b1812750bd8bba14694095a913276c4e592e284ef45aef9'


def checked(inputs, name, bps, end=None):
    tape, plan, study, rights = inputs
    with execution_model(bps):
        result = replay(inputs, name, end)
    if end:
        tape, plan = A.nominal.gate.through(tape, plan, end)
        tape, plan, study, rights, _ = PAIR.physical_prefix(tape, plan, study, rights)
    account = audit.reconcile(result['book'], tape, plan, rights, bps)
    assert not D(account['maximum_nav_error_usd']) and not account['stop']
    assert len(account['execution_sessions']) == len(study)
    return result, account


def causal(inputs, name, bps, short):
    tape, plan, study, rights = inputs
    marks = tape[0].copy()
    mask = (marks.index.get_level_values('date') == pd.Timestamp(END)) & marks[PRICE].gt(0)
    marks.loc[mask, PRICE] = (marks.loc[mask, PRICE] * 1.20).round(2)
    assert mask.sum() and (marks.loc[mask, PRICE] > tape[0].loc[mask, PRICE]).all()
    changed = (marks, *tape[1:]), plan, study, rights
    other, rec = checked(changed, name, bps, END)
    left, right = short['book'], other['book']
    previous = sorted(tape[3])[sorted(tape[3]).index(END)-1]
    prior = A.dated_fields(left, previous)
    assert A.encoded(prior) == A.encoded(A.dated_fields(right, previous))
    assert prior['submitted'] == right['submitted'] == left['submitted']
    assert len(prior['signals']) == 2 and short['risk'] == other['risk']
    assert left['fills'] != right['fills'] and left['daily'][-1] != right['daily'][-1]
    return dict(day=END, changed_closes=int(mask.sum()), previous_day=previous,
                unchanged_sha256=A.trace_receipt(prior), changed_trace=A.trace_receipt(right),
                risk_and_both_batches_equal=True, altered_execution=rec['execution_sessions'][str(END)],
                original_fills=sum(d == END for d, *_ in left['fills']), retries=other['retries'])


def metrics(full, account, zero):
    book = full['book']
    row = PAIR.previous.summarize(A.compact(book, None), full['risk'], LIMIT)
    assert book['submitted'][0] == zero['submitted'][0]
    changed = [str(d) for (d, n, orders), (d0, n0, old) in zip(book['submitted'], zero['submitted'], strict=True)
               if (d, n, orders) != (d0, n0, old)]
    days = account['execution_sessions']
    for state in days.values():
        state['equity_share'] = D(state['marked_positions_usd']) / D(state['nav_usd'])
    slippage = sum(D(r['units']) * (D(r['execution_quote_usd']) - D(r['nominal_close_usd']))
                   for st in days.values() for r in st['orders'] if r['status'] == 'filled')
    assert slippage >= 0
    nav = D(account['terminal_nav_usd'])
    control = D(zero['summary']['terminal_nav_usd'])
    return dict(summary=book['summary'], ledger_sha256=A.trace_receipt(book),
                net_log_bp=(nav / 100000).ln()*10000, delta_log_bp=(nav/control).ln()*10000,
                delta_usd=nav-control, slippage_usd=slippage, costs_usd=slippage+D(account['fees_usd']),
                submitted_changes=changed, peak_equity_share=max(r['marked_positions_usd']/r['nav_usd'] for r in book['daily']),
                peak_after_execution=max(r['equity_share'] for r in days.values()),
                max_selected_moment=max(r['K_t'] for r in full['risk'].values()),
                max_selected_probability=max(r['upper_monthly_loss_probability'] for r in full['risk'].values()),
                fallback_count=sum(r['fallback_used'] for r in full['risk'].values()),
                risk_counts=row['counts'], terminal_loss_usd=100000-nav,
                audit={k:v for k,v in account.items() if k not in ('execution_sessions','rights_activity')})


def pairwise(rows):
    out = {}
    for a, b in combinations(BLEND.POLICIES, 2):
        x, y = rows[a], rows[b]
        out[a+' minus '+b] = dict(log_bp=x['net_log_bp']-y['net_log_bp'],
                                   nav_usd=D(x['audit']['terminal_nav_usd'])-D(y['audit']['terminal_nav_usd']),
                                   change_in_gap_bp=x['delta_log_bp']-y['delta_log_bp'])
    return out


def grid(inputs, check):
    assert sha(HERE/'baseline.json') == NATIVE_SHA
    control = read(HERE/'baseline.json')
    assert control['manifest_sha256'] == sha(HERE/'manifest.json')
    assert control['code_sha256'] == sha(HERE/'baseline.py')
    for row in control['books'].values():
        for filename, digest in row['trace'].items():
            assert sha(HERE/filename) == digest
    freeze = dict(baseline_sha256=NATIVE_SHA, manifest_sha256=control['manifest_sha256'],
                  code={k:sha(HERE/k) for k in ('execution.py','audit.py','run.py','baseline.py','inputs.py')})
    persist('grid_lock.json', encode(freeze), check)
    results, zeros = {}, {}
    for bps in fixed.BPS:
        rows, trials = {}, {}
        for name in BLEND.POLICIES:
            print('prefix + mutation', bps, name, flush=True)
            short, _ = checked(inputs, name, bps, END)
            proof = causal(inputs, name, bps, short)
            trials[name] = short, proof
        for name, (short, proof) in trials.items():
            print('year', bps, name, flush=True)
            full, account = checked(inputs, name, bps)
            prefix_check(full, short)
            if not bps:
                path = HERE / f'native_{name}.json.gz'
                assert gzip.decompress(path.read_bytes()) == encode(dict(full=full, short=short))
                zeros[name] = full['book']
            item = metrics(full, account, zeros[name])
            filename = f'ledger_{name}_{bps}.json.gz'
            persist(filename, packed(dict(full=full, account=account, short=short, mutation=proof)), check)
            rows[name] = item | dict(trace={filename:sha(HERE/filename)}, prefix=A.trace_receipt(short['book']),
                                     physical=short['physical'], changed_closes=proof['changed_closes'],
                                     mutation_fills=proof['altered_execution']['fills'], original_fills=proof['original_fills'])
            print(name, bps, item['summary'], item['delta_usd'], item['risk_counts'], flush=True)
        results[str(bps)] = dict(rows=rows, pairs=pairwise(rows))
        persist(f'grid_{bps}.json', encode(results[str(bps)]), check)
        if bps == 0:
            print('Native identity and rational reconciliation OK', sha(HERE/'grid_0.json'), flush=True)
    persist('result.json', encode(dict(grid=results, lock_sha256=sha(HERE/'grid_lock.json'),
                                      direction_control=fixed.direction_witness())), check)
    print('OK', sha(HERE/'result.json'), flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = cli.parse_args()
    verify()
    inputs = load()
    if args.check or not (HERE/'baseline.json').exists():
        baseline(inputs, args.check)
    grid(inputs, args.check)
