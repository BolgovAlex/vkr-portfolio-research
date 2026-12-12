"""Run the original guarded strategy without any execution adapter."""
from datetime import date
from decimal import Decimal as D
from fractions import Fraction
import gzip
import json
from unittest.mock import patch

from .inputs import A, ARCHIVE, BLEND, HERE, PAIR, YEAR, encode, fixed, load, manifest, read, sha

END = date(2021, 2, 1)
CAP = Fraction(1, 20)
G = PAIR.guard
LIMIT = G.equal_step_limit()


def persist(name, raw, check):
    path = HERE / name
    if check:
        if path.read_bytes() != raw:
            raise ValueError(f'Changed receipt {name}')
    else:
        with path.open('xb') as f:
            f.write(raw)


def packed(obj):
    return gzip.compress(encode(obj), compresslevel=6, mtime=0)


def verify():
    assert encode(manifest()) == (HERE / 'manifest.json').read_bytes()
    assert CAP == dict(PAIR.CAPS)[BLEND.CAP_NAME]
    assert str(LIMIT) == read(fixed.REFERENCE)['setup']['g']


def replay(inputs, name, end=None):
    tape, plan, study, rights = inputs
    if end:
        tape, plan = A.nominal.gate.through(tape, plan, end)
    with patch.object(G.policy, '_candidates', G.grid.refined_candidates):
        (book, stop, risk), retries, cut = PAIR.replay_scoped(
            G.observed_book, A.replay, PAIR.VARIANT, study, tape, plan, LIMIT, True,
            forecast=name, cap=CAP, rights=rights, market=False)
    if stop:
        raise RuntimeError(f'{name} stopped: {stop}')
    assert [r['date'] for r in book['daily']] == list(tape[3])
    assert len(book['signals']) == len(tape[2]) == (2 if end else 12)
    assert not D(book['accounting']['maximum_nav_error_usd'])
    assert D(plan['commission_bps_per_side']) == 3
    return dict(book=book, risk=risk, retries=retries, physical=cut)


def prefix_check(full, short):
    A.nominal.verify_prefix(full['book'], short['book'])
    assert A.encoded(A.dated_fields(full['book'], END)) == A.encoded({k: short['book'][k] for k in A.FIELDS})
    assert all(full['risk'][day] == row for day, row in short['risk'].items())


def compare(name, book):
    source = read(fixed.REFERENCE)['forecasts'][name]['calendar_2021']
    archive = source['book']
    lines = read(ARCHIVE)['outcomes'][name]['scenarios']['0']['lines']
    old = {(r['session'], r['issue']): (D(r['units']), D(r['original_price_usd']), D(r['original_fee_usd'])) for r in lines}
    new = {(str(d), key): (q, p, f) for d, key, q, p, f in book['fills']}
    assert len(old) == len(lines) == archive['summary']['filled_lines'] and len(new) == len(book['fills'])
    diff = [dict(session=k[0], issue=k[1], archive=old.get(k), native=new.get(k))
            for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]
    actual = A.trace_receipt(book)
    first = A.trace_receipt(A.dated_fields(book, sorted(row['date'] for row in book['daily'])[1]))
    return dict(archive=archive, native=A.compact(book, None),
                matches={k: actual[k] == archive['ledger_sha256'][k] for k in actual},
                first_close_prefix_matches=first == source['causal_prefix']['ledger_sha256'],
                delta={k: D(str(book['summary'][k])) - D(str(v)) for k, v in archive['summary'].items()},
                differing_fill_keys=len(diff), first_difference=diff[:1], changed_fills=diff)


def baseline(inputs, check):
    rows = {}
    for name in BLEND.POLICIES:
        print('native 0', name, flush=True)
        short = replay(inputs, name, END)
        full = replay(inputs, name)
        prefix_check(full, short)
        row = compare(name, full['book'])
        receipt = packed(dict(full=full, short=short))
        filename = f'native_{name}.json.gz'
        persist(filename, receipt, check)
        row['trace'] = {filename: sha(HERE/filename)}
        rows[name] = row
        print(name, row['matches'], row['delta'], row['first_difference'], flush=True)
    label = 'archive' if all(all(r['matches'].values()) for r in rows.values()) else 'windows-v1'
    record = dict(reference=label, manifest_sha256=sha(HERE/'manifest.json'), code_sha256=sha(HERE/'baseline.py'), books=rows)
    persist('baseline.json', encode(record), check)
    print('Baseline', label, sha(HERE/'baseline.json'), flush=True)


if __name__ == '__main__':
    import sys
    verify()
    baseline(load(), '--check' in sys.argv)
