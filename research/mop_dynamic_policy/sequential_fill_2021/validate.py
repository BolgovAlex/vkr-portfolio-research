"""Additional controls on saved books. No fitting or new strategy decisions."""
from collections import defaultdict
from copy import deepcopy
from datetime import date
from decimal import Decimal as D, localcontext
import gzip
import json
import sys
from unittest.mock import patch

from . import audit
from .baseline import persist, verify
from .inputs import A, ARCHIVE, BLEND, HERE, encode, fixed, load, read, sha

s09 = A.nominal.s09


def restore_archive(inputs, name, local):
    """The archived projection contains all executed orders. All archived orders filled."""
    tape, plan, _, rights = inputs
    source = read(fixed.REFERENCE)['forecasts'][name]['calendar_2021']['book']
    summary = source['summary']
    records = read(ARCHIVE)['outcomes'][name]['scenarios']['0']['lines']
    assert len(records) == summary['submitted_lines'] == summary['filled_lines'] and not source['execution_refusals']
    batches = defaultdict(list)
    for r in records:
        batches[r['signal']].append((r['issue'], D(r['units']), D(r['submitted_limit_usd'])))

    def send(state, signal, *args, **kwargs):
        return tuple(batches[str(signal.signal_date.iloc[0].date())])

    def orders(case, plan, signal, *args):
        return send(None, signal)

    with localcontext() as ctx, rights.adapt():
        ctx.prec = 40
        with patch.object(s09.ENGINE, 'order_batch', send):
            trace = s09.ENGINE.replay(plan, tape, start=min(tape[3]), policy='archive',
                                      bps=plan['commission_bps_per_side'])
        with patch.object(s09.VERIFIER, 'recalculate_orders', orders):
            account, daily = s09.VERIFIER.reconcile({'name':'archive'}, plan, tape, trace, {})
    assert account == source['accounting']
    reconstructed = dict(submitted=trace[1], fills=trace[2], daily=daily)
    hashes = A.trace_receipt(dict(signals={}, **reconstructed))
    hashes.pop('signals')
    assert all(value == source['ledger_sha256'][key] for key, value in hashes.items())
    differences = {}
    for key in reconstructed:
        left, right = reconstructed[key], local[key]
        for x, y in zip(left, right):
            if A.encoded(x) != A.encoded(y):
                differences[key] = dict(archive=x, native=y)
                break
    return dict(archive_hashes_matched=hashes, first_difference=differences,
                same_accounting=True, checked_marks=len(daily), checked_fills=len(trace[2]))


def unpack(book):
    for r in book['daily']:
        r['date'] = date.fromisoformat(r['date'])
    for k in ('submitted', 'fills'):
        for r in book[k]:
            r[0] = date.fromisoformat(r[0])
    for _, _, lines in book['submitted']:
        for line in lines:
            line[1], line[2] = D(line[1]), D(line[2])
    for state in book['signals'].values():
        for candidate in state['package_audit']['candidates']:
            for line in candidate['orders']:
                line[1], line[2] = D(line[1]), D(line[2])
    return book


def check_persisted(inputs, book, shock):
    tape, plan, _, rights = inputs
    actual = audit.reconcile(book, tape, plan, rights, shock)
    assert D(actual['maximum_nav_error_usd']) == 0
    failures = {}
    for key in ('fill', 'settled_cash_usd', 'nav_usd', 'dividend_receivables_usd', 'unsettled_sales_usd'):
        bad = deepcopy(book)
        if key == 'fill':
            bad['fills'][0][3] = D(bad['fills'][0][3]) + D('0.01')
        else:
            row = next(r for r in bad['daily'] if D(r[key]))
            row[key] = D(row[key]) + D('0.01')
        try:
            audit.reconcile(bad, tape, plan, rights, shock)
        except ValueError as error:
            failures[key] = str(error)
        else:
            raise AssertionError(f'Undetected corruption {key}')
    return failures


def validate(inputs):
    result = read(HERE/'result.json')
    out = {}
    for name in BLEND.POLICIES:
        print('archive and stored traces', name, flush=True)
        with gzip.open(HERE/f'native_{name}.json.gz') as stream:
            zero = json.load(stream)['full']['book']
        archive = restore_archive(inputs, name, zero)
        rows = {}
        for shock in fixed.BPS:
            row = result['grid'][str(shock)]['rows'][name]
            (filename, digest), = row['trace'].items()
            assert sha(HERE/filename) == digest
            with gzip.open(HERE/filename) as stream:
                raw = json.load(stream)
            book = raw['full']['book']
            assert A.trace_receipt(book) == row['ledger_sha256']
            if not shock:
                assert zero == book
            failures = check_persisted(inputs, unpack(book), shock)
            # Direct price and fee change on the *local* original fills. This is diagnostic only.
            difference = D(0)
            for day in base_sessions.values() if shock else raw['account']['execution_sessions'].values():
                for order in day['orders']:
                    assert order['status'] == 'filled'
                    q = D(order['units'])
                    close = D(order['nominal_close_usd'])
                    price = fixed.price_study.execution_price(close, q, shock)
                    assert fixed.price_study.limit_allows(q, price, D(order['limit_usd']))
                    difference -= (q + abs(q)*D('0.0003')) * (price-close)
            if not shock:
                base_sessions = raw['account']['execution_sessions']
            residual = D(row['delta_usd']) - difference
            if not row['submitted_changes']:
                assert residual == 0
            rows[str(shock)] = dict(rejected=failures, fixed_local_fill_delta_usd=difference,
                                    sequential_minus_fixed_usd=residual)
        out[name] = dict(archive=archive, checks=rows)
    return dict(books=out, code_sha256=sha(HERE/'validate.py'), result_sha256=sha(HERE/'result.json'))


if __name__ == '__main__':
    verify()
    data = validate(load())
    persist('validation.json', encode(data), '--check' in sys.argv)
    print('OK', sha(HERE/'validation.json'))
