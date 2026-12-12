"""Check the execution-only effect up to the first different order, from saved traces."""
from decimal import Decimal as D
import gzip
import json
import sys

from .baseline import persist
from .inputs import BLEND, HERE, encode, read, sha


def receipt(name, bps, grid):
    row = grid[str(bps)]['rows'][name]
    (filename, digest), = row['trace'].items()
    assert sha(HERE/filename) == digest
    with gzip.open(HERE/filename) as stream:
        return json.load(stream)


def check(before, after):
    zero, shock = [x['full']['book'] for x in (before, after)]
    first = min(zero['signals'])
    assert zero['daily'][0] == shock['daily'][0] and zero['signals'][first] == shock['signals'][first]
    assert before['full']['risk'][first] == after['full']['risk'][first]
    same = []
    first_change = None
    for a, b in zip(zero['submitted'], shock['submitted'], strict=True):
        assert a[:2] == b[:2]
        if a != b:
            first_change = a[0]
            break
        same.append(a[0])
    assert same
    left, right = [x['account']['execution_sessions'] for x in (before, after)]
    delta, checked = D(0), []
    for day, state in left.items():
        if state['signal'] not in same:
            break
        new = right[day]
        for field in ('positions','nominal_position_marks_usd','open_dividend_claims','marked_positions_usd'):
            assert state[field] == new[field]
        for a,b in zip(state['orders'], new['orders'], strict=True):
            for k in ('units','security_id','nominal_close_usd','limit_usd','status'):
                assert a[k] == b[k]
            assert a['status'] == 'filled'
            diff = D(b['execution_quote_usd']) - D(a['nominal_close_usd'])
            q = D(a['units'])
            assert diff*q > 0
            delta -= diff*(q+abs(q)*D('0.0003'))
        cash_delta = sum(D(new[k])-D(state[k]) for k in ('settled_cash_usd','unsettled_sales_usd'))
        assert delta == cash_delta == D(new['nav_usd']) - D(state['nav_usd'])
        checked.append(dict(session=day, cumulative_delta_usd=delta))
    assert len(checked) == len(same) and delta < 0
    if first_change:
        a, b = [book['signals'][first_change] for book in (zero, shock)]
        assert a['positions'] == b['positions'] and D(b['nav_usd']) - D(a['nav_usd']) == delta
        assert D(b['settled_cash_usd']) - D(a['settled_cash_usd']) == delta
    return dict(first_different_order=first_change, same_batches=len(same), verified=checked)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions must be enabled')
    grid = read(HERE/'result.json')['grid']
    pairs = {}
    for name in BLEND.POLICIES:
        zero = receipt(name, 0, grid)
        pairs[name] = {str(b):check(zero, receipt(name, b, grid)) for b in (10,25)}
    result = dict(pairs=pairs, code_sha256=sha(HERE/'isolation.py'), result_sha256=sha(HERE/'result.json'))
    persist('isolation.json', encode(result), '--check' in sys.argv)
    print('OK', sha(HERE/'isolation.json'))
