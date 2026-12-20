"""Single-use subprocess for ONE already frozen, physically bounded input."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c
from common import need, enc, sha, BRANCH, RUN, WORK, BASE


def stamp():
    return datetime.now(timezone.utc).isoformat()


def journal(label, step, **values):
    with (RUN/'steps.jsonl').open('ab') as log:
        log.write(enc(dict(utc=stamp(), label=label, step=step, **values))+b'\n')
        log.flush()
        os.fsync(log.fileno())


def restricted(label):
    own = WORK/(label+'.json.gz')
    local = {RUN/'active', RUN/'steps.jsonl', RUN/(label+'.started'),
             RUN/(label+'.ledger.json'), RUN/(label+'.json')}

    def hook(event, args):
        if event != 'open' or not isinstance(args[0], (str, bytes, os.PathLike)):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        if path.is_relative_to(BASE) and path.suffix not in ('.py', '.pyc'):
            raise RuntimeError('worker must not read BASE data '+path.name)
        if path.is_relative_to(WORK) and path != own and path not in local:
            raise RuntimeError('worker attempted other data')
        if path.is_relative_to(c.HERE) and path.suffix not in ('.py', '.pyc'):
            raise RuntimeError('worker must not read adapter data '+path.name)

    sys.addaudithook(hook)


def inputs(meta):
    label = meta['label']
    restricted(label)
    import tape
    from threadpoolctl import threadpool_limits
    need(c.runtime() == meta['environment'], 'worker runtime')
    need(all(meta['modules'].get(k) == v for k, v in c.imported().items()), 'worker modules')
    need(tape.nominal.BRANCHES[BRANCH] == ('history', 'markowitz', False), 'branch')
    need('LINEAR_OPTIONS' in tape.nominal.solve_allocation.__globals__, 'HiGHS controls')
    binary = gzip.decompress((WORK/(label+'.json.gz')).read_bytes())
    need(sha(binary) == meta['sha256'], 'case bytes')
    d = json.loads(binary)
    need(meta['calendar'] == list(d['clocks']), 'only dated calendar')
    c.check_data(d, meta['calendar'], label)
    market, plan, rights, study = tape.unpack(d)
    need(plan['first_session'] == c.ORIGIN and plan['commission_bps_per_side'] == '3'
         and plan['initial_capital_usd'] == '100000' and plan['limit_band'] == '0.05'
         and plan['cash_interest_rate'] == '0', 'fixed settings')
    return tape, market, plan, rights, study, d, threadpool_limits


def arguments(np, args, kw):
    method, returns, probability = args
    need(method == 'markowitz' and kw['gamma'] == 3 and kw['fee_rate'] == 0.0003
         and kw['max_risky_weight'] == 0.8, 'allocation settings')
    need(set(kw) == {'max_weight', 'max_risky_weight', 'gamma', 'current_weights', 'fee_rate'},
         'parameters')
    caps = np.asarray(kw['max_weight'])
    need(len(caps) >= 16 and (caps[:16] == 0.1).all() and (caps[16:] == 0).all(), 'caps')

    def as_key(a):
        v = np.asarray(a)
        return (v.dtype.str, v.shape, v.tobytes())

    return (method, as_key(returns), as_key(probability), as_key(caps),
            as_key(kw['current_weights']), kw['gamma'], kw['fee_rate'], kw['max_risky_weight'])


def day_records(data, account, book):
    result = []
    orders = {str(row[0]): row[2] for row in book['submitted']}
    prior = ()
    prev = set()
    for t, (held, prices) in account.items():
        day = str(t)
        names = data['study'][day][0] if day in data['study'] else []
        ids = prev | set(held) | set(names) | {i[0] for i in prior} | {i[0] for i in orders.get(day, ())}
        table = data['events'].get(day, {})
        events = {key: dict(cash=str(x['cash_usd']), ratio=str(x['split_ratio']), payable=x['payable_on'],
                            blocked=x['cash_failure'] or x['basis_failure']) for key, x in table.items()}
        out = dict(date=day, held=held, marks={k: p for k, p in prices.items() if k in ids}, events=events,
                   settlement=data['releases'][day], tradable=[k for d, k in data['access'] if d == day],
                   halted=[k for d, k in data['halts'] if d == day],
                   spin={parent: [child, num, den] for d, parent, child, num, den in data['spin'] if d == day},
                   fractions={parent: child for d, parent, child in data['fractions'] if d == day})
        if names:
            out['references'] = {row[1]: str(row[4]) for row in data['signals'][day] if row[1] in names}
        result.append(out)
        prior = orders.get(day, ())
        prev = set(held)
    return result


def rejected(book):
    # Attribute non-fills on the next session using the same ordered reasons.
    from decimal import Decimal as D
    bydate = {day: batch for day, _, batch in book['submitted']}
    done = {(t, k) for t, k, *_ in book['fills']}
    refusals = []
    for before, now in zip(book['audit'], book['audit'][1:]):
        if before['date'] not in bydate:
            continue
        for key, q, limit in bydate[before['date']]:
            if (now['date'], key) in done:
                continue
            price = now['marks'].get(key)
            event = now['events'].get(key)
            if key in now['halted']:
                reason = 'source_halt_at_close'
            elif key not in now['tradable']:
                reason = 'no_independent_positive_volume_on_session'
            elif price is None or (event and (event['blocked'] or D(event['ratio']) != 1)):
                reason = 'unknown_price_or_event'
            elif D(q)*(D(price)-D(limit)) > 0:
                reason = 'outside_presubmitted_limit'
            else:
                reason = 'insufficient_settled_cash'
            refusals.append(dict(date=now['date'], key=key, reason=reason))
    need(dict(Counter(x['reason'] for x in refusals)) == book['execution_refusals'], 'refusal attribution')
    return refusals


def execute(meta, loaded):
    tape, market, plan, rights, study, d, threads = loaded
    a, n, np = tape.annual, tape.nominal, tape.np
    label = meta['label']
    need(os.environ.get('M2_AUTH') == meta['token'] and (RUN/'active').read_text() == label, 'no permit')
    with (RUN/(label+'.started')).open('x') as stampfile:
        stampfile.write(stamp())
    cache = []
    account = {}
    state = SimpleNamespace(check=False, reads=0)
    solver = n.solve_allocation
    original = type(rights).reconcile
    replay = n.s09.ENGINE.replay
    dates = list(d['signals'])

    def solve(*args, **kw):
        key = arguments(np, args, kw)
        if state.check:
            j = state.reads
            need(j < len(cache) and cache[j][0] == key, 'verifier allocation arguments')
            state.reads += 1
            return cache[j][1]
        j = len(cache)
        need(j < len(dates) and meta['offset']+j < 54, 'decision budget')
        number = meta['offset']+j+1
        journal(label, 'solve_before', number=number, day=dates[j], argument_sha256=sha(repr(key).encode()))
        try:
            result = solver(*args, **kw)
        except Exception as exc:
            journal(label, 'solve_error', number=number, reason=str(exc))
            raise
        journal(label, 'solve_after', number=number, success=bool(result.success), iterations=result.iterations,
                gap=result.optimality_gap, weights_sha256=sha(enc(list(result.weights))) if result.success else None)
        need(result.success, 'solver '+result.status+': '+result.message)
        cache.append((key, result))
        return result

    def capture(*args, **kw):
        ret = replay(*args, **kw)
        c.dump(RUN/(label+'.ledger.json'), ret)
        return ret

    def audit(self, case, settings, inputs, trace, funds, positions, *, mutation=None):
        state.check = True
        ret = original(self, case, settings, inputs, trace, funds, positions, mutation=mutation)
        account.update(positions)
        return ret

    # SciPy forwards the HiGHS-specific threads option to linprog's backend.
    with (threads(limits=1), patch.dict(solver.__globals__['LINEAR_OPTIONS'], {'threads': 1}),
          rights.adapt(), a.use_economic_units(rights.locked_ids),
          patch.object(type(rights), 'reconcile', audit), patch.object(n, 'solve_allocation', solve),
          patch.object(n.s09.ENGINE, 'replay', capture)):
        book, stop = a.replay(BRANCH, study, market, plan)
    compact = a.compact(book, stop)
    book.update(status=compact['status'], missing_input=stop, label=label, weight=meta['weight'],
                ledger_sha256=compact['ledger_sha256'], optimization_calls=len(cache), verification_reads=state.reads,
                input_sha256=meta['sha256'], audit=day_records(d, account, book))
    # Save the observed fields even when a later gate rejects this book.
    file = RUN/(label+'.json')
    c.dump(file, book)
    need(not stop, 'incomplete: '+str(stop))
    need(len(cache) == state.reads == len(dates), 'decision count')
    book = c.read(file)
    book['refusals'] = rejected(book)
    c.dump(file, book)
    c.check_book(book, meta['calendar'], dates, [v[0][2] for v in d['signals'].values()])
    need(c.receipt(book) == book['ledger_sha256'], 'serialization')
    need(all(meta['modules'].get(k) == v for k, v in c.imported().items()), 'late import')


if __name__ == '__main__':
    meta = json.load(sys.stdin)
    need(meta['label'] in c.LABELS, 'unknown case')
    loaded = inputs(meta)
    if sys.argv[1:] == ['--worker']:
        execute(meta, loaded)
    else:
        need(sys.argv[1:] == ['--data-check'], 'worker mode')
        print('checked', meta['label'])
