#!/usr/bin/env python3
"""Independent review of R23 conditional IOC using the prepared kit."""
from collections import Counter
import csv
from copy import deepcopy
from fractions import Fraction as F
from hashlib import sha256
from itertools import accumulate, product
import json
from math import ceil, floor
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

NANO = 1_000_000_000
BOUNDARIES = tuple(s * NANO for s in range(10 * 3600, 15 * 3600 + 31 * 60, 30 * 60))
DELAYS = (0, 100, 1000)
SYMBOLS = ('AMZN', 'INTC', 'MSFT')
FILL_COLUMNS = ('case_id', 'status', 'visible_shares', 'unfilled_visible',
                'gross_usd', 'fee_usd', 'vwap_usd', 'reason')
COST_META = ('case_id', 'status', 'reason', 'scope', 'visible_shares', 'unfilled_visible')
COST_DOLLAR = ('movement_usd', 'spread_usd', 'depth_usd', 'pre_fee_usd', 'fee_usd', 'total_usd')
COST_RATIO = ('movement_bps_signal', 'spread_bps_signal', 'depth_bps_signal',
              'fee_bps_signal', 'total_bps_signal', 'slippage_bps_arrival', 'depth_bps_arrival')
MONEY = FILL_COLUMNS[2:7] + COST_DOLLAR + COST_RATIO


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as stream:
        parsed = csv.DictReader(stream, strict=True)
        return tuple(parsed.fieldnames or ()), list(parsed)


def keyset(inputs, kit):
    _, registry = read_csv(kit)
    assert len(registry) == 3 and {row['symbol'] for row in registry} == set(SYMBOLS)
    executions, orders, books = {}, {}, {}
    for entry in registry:
        sym = entry['symbol']
        paths = inputs / sym
        assert digest(paths / 'orders.csv') == entry['orders_sha256'], sym
        assert digest(paths / 'snapshots.jsonl') == entry['snapshots_sha256'], sym
        snapshots = [json.loads(line) for line in (paths / 'snapshots.jsonl').read_text().splitlines()]
        expected = [s + delay * 1_000_000 for s in BOUNDARIES for delay in DELAYS]
        assert [x['bound_ns'] for x in snapshots] == expected
        assert len(snapshots) == int(entry['snapshots']) == 36
        assert sum(x['status'] == 'OK' for x in snapshots) == int(entry['ok'])
        last = None
        for snap in snapshots:
            assert snap['symbol'] == sym and snap['status'] == 'OK' and snap['reason'] == ''
            assert 0 < snap['row'] <= int(entry['events'])
            assert snap['time_ps'] < snap['bound_ns'] * 1000
            assert snap['age_ps'] == snap['bound_ns'] * 1000 - snap['time_ps'] <= 60 * NANO * 1000
            if last:
                assert (snap['time_ps'], snap['row']) >= (last['time_ps'], last['row'])
                assert snap['row'] >= last['row']
                if snap['row'] == last['row']:
                    assert (snap['time_ps'], snap['asks'], snap['bids']) == (last['time_ps'], last['asks'], last['bids'])
            for direction, side in ((1, 'asks'), (-1, 'bids')):
                levels = snap[side]
                signed = [direction * p for p, q in levels]
                assert 1 <= len(signed) <= 10 and signed == sorted(set(signed))
                assert all(0 < p < 9999999999 and q > 0 for p, q in levels)
            assert snap['bids'][0][0] < snap['asks'][0][0]
            last = snap
        books.update({(sym, snap['bound_ns']): snap for snap in snapshots})
        _, observed = read_csv(paths / 'orders.csv')
        by_case = {row['case_id']: row for row in observed}
        assert len(by_case) == len(observed) == int(entry['cases']) == 864
        for bound, side, n, offset in product(BOUNDARIES, ('BUY', 'SELL'), (100, 500, 2000, 10000), (0, 10, 100)):
            d = 1 if side == 'BUY' else -1
            base = books[sym, bound]['asks' if d == 1 else 'bids'][0][0]
            cent = F(base, 100) * (1 + d * F(offset, 10_000))
            limit = (floor(cent) if d == 1 else ceil(cent)) * 100
            key = f'{sym}-{bound // NANO}-{side}-{n}-{offset}'
            assert key not in orders
            orders[key] = set()
            for delay in DELAYS:
                case = f'{key}-{delay}'
                arrival = bound + delay * 1_000_000
                row = by_case.pop(case)
                assert row == {k: str(v) for k, v in dict(
                    case_id=case, order_id=key, symbol=sym, signal_ns=bound, arrival_ns=arrival,
                    delay_ms=delay, side=side, shares=n, offset_bp=offset, limit_1e4=limit).items()}, case
                executions[case] = row
                orders[key].add(delay)
    assert len(orders) == 864 and all(delays == set(DELAYS) for delays in orders.values())
    assert len(books) == 108 and len(executions) == 2592
    return executions, books


def oracle(order, signal, arrival):
    case, side = order['case_id'], order['side']
    Q, limit = int(order['shares']), int(order['limit_1e4']) if order['limit_1e4'] else None
    d = 1 if side == 'BUY' else -1
    fill = dict.fromkeys(FILL_COLUMNS, '')
    cost = dict.fromkeys((*COST_META, *COST_DOLLAR, *COST_RATIO), '')
    fill['case_id'] = cost['case_id'] = case
    for label, snap in (('SIGNAL', signal), ('ARRIVAL', arrival)):
        if snap['status'] != 'OK':
            fill.update(status='UNKNOWN', reason=label)
            cost.update(status='UNKNOWN', reason=label, scope='UNAVAILABLE')
            return fill, cost
    depth = arrival['asks' if d == 1 else 'bids']
    eligible = [(p, v) for p, v in depth if d * p <= d * limit]
    endpoints = [0, *accumulate(v for p, v in eligible)]
    q = min(Q, endpoints[-1])
    amounts = [min(q, b) - min(q, a) for a, b in zip(endpoints, endpoints[1:])]
    gross = sum((F(p, 10_000) * taken for (p, _), taken in zip(eligible, amounts)), F(0))
    fee = 3 * gross / 10_000
    if q == Q:
        status, reason = 'FULL', ''
    elif q == 0:
        status, reason = 'REJECT', ''
    elif len(depth) == len(eligible) and d * (depth[-1][0] - limit) < 0:
        status, reason = 'UNKNOWN', 'DEPTH'
    else:
        status, reason = 'PARTIAL', ''
    meta = dict(status=status, reason=reason, visible_shares=q, unfilled_visible=Q-q)
    fill.update(meta, gross_usd=gross, fee_usd=fee, vwap_usd=gross / q if q else '')
    cost.update(meta, scope='VISIBLE_ONLY' if reason == 'DEPTH' else 'COMPLETE')
    if not q:
        cost.update(dict.fromkeys(COST_DOLLAR, 0))
        return fill, cost
    signal_mid, arrival_mid = [F(s['asks'][0][0] + s['bids'][0][0], 20_000)
                               for s in (signal, arrival)]
    best = F(depth[0][0], 10_000)
    actual = d * gross
    signal_value, arrival_value, best_value = (d * q * p for p in (signal_mid, arrival_mid, best))
    movement, spread, through = arrival_value - signal_value, best_value - arrival_value, actual - best_value
    pre_fee = actual - signal_value
    assert movement + spread + through == pre_fee and spread > 0 and through >= 0
    usd = (movement, spread, through, pre_fee, fee, pre_fee + fee)
    bps = [10_000 * v / (q * signal_mid) for v in (movement, spread, through, fee, pre_fee+fee)]
    assert sum(bps[:4]) == bps[4]
    bps += [10_000 * v / (q * arrival_mid) for v in (actual - arrival_value, through)]
    cost.update(zip(COST_DOLLAR, usd))
    cost.update(zip(COST_RATIO, bps))
    return fill, cost


def normal(row):
    return {k: F(v) if k in MONEY and v != '' else v for k, v in row.items()}


def same(actual, expected):
    for name in expected:
        # Failures mention only field and derived case id
        assert actual[name] == expected[name], (expected['case_id'], name)


def output(path, expected, suffix=''):
    receipts = {}
    for fname, column_names, index in (
            ('fills.csv', FILL_COLUMNS, 0),
            ('costs.csv', (*COST_META, *COST_DOLLAR, *COST_RATIO), 1)):
        csvpath = path / (suffix + fname)
        headers, rows = read_csv(csvpath)
        assert headers == column_names
        assert [r['case_id'] for r in rows] == sorted(expected)
        for row in rows:
            same(normal(row), expected[row['case_id']][index])
        receipts[fname] = digest(csvpath)
    return receipts


def invoke(run_path, inputs, out):
    return subprocess.run([sys.executable, '-I', '-S', '-B', str(run_path), str(inputs), str(out)],
                          capture_output=True, text=True, timeout=30)


def artificial(run_path):
    module = runpy.run_path(str(run_path))
    execute, validate = module['execute_case'], module['validate_snapshot']
    before, after = BOUNDARIES[0], BOUNDARIES[0] + 100_000_000
    def snapshot(bound, asks, bids, age=1, **change):
        return dict(dict(symbol='TEST', bound_ns=bound, row=1, time_ps=bound*1000-age, age_ps=age,
                         asks=asks, bids=bids, status='OK', reason=''), **change)

    ask = [[1_000_100, 100], [1_000_300, 150]]
    bid = [[999_900, 100], [999_700, 150]]
    signal, arrival = snapshot(before, ask, bid), snapshot(after, ask, bid)
    checks = {}

    def case(name, side, shares, limit, arrive=arrival, sig=signal):
        row = dict(case_id=name, order_id=name, symbol='TEST', side=side, shares=shares,
                   limit_1e4=limit, signal_ns=before, arrival_ns=after, delay_ms=100, offset_bp=0)
        expected = oracle(row, sig, arrive)
        got = tuple(normal(v) for v in execute(row, sig, arrive))
        for g, e in zip(got, expected):
            same(g, e)
        checks[name] = {'status': got[0]['status'], 'scope': got[1]['scope']}
        return got

    for side, sign, last, strict, reject in (
            ('BUY', 1, 1_000_300, 1_000_400, 1_000_000),
            ('SELL', -1, 999_700, 999_600, 1_000_000)):
        fill, cost = case(side + '_200', side, 200, last)
        assert fill['vwap_usd'] == 100 + sign * F(2, 100)
        assert fill['fee_usd'] == (F('6.0012') if sign == 1 else F('5.9988'))
        assert cost['spread_usd'] == cost['depth_usd'] == 2 and cost['slippage_bps_arrival'] == 2
        for kind, limit, status, q in (('edge', last, 'PARTIAL', 250), ('depth', strict, 'UNKNOWN', 250),
                                      ('reject', reject, 'REJECT', 0)):
            fill, cost = case(side + '_' + kind, side, 300, limit)
            assert (fill['status'], fill['visible_shares']) == (status, q)
            if kind == 'reject':
                assert all(cost[n] == '' for n in COST_RATIO) and fill['vwap_usd'] == ''

    lower = snapshot(after, [[998_100, 100], [998_300, 150]], [[997_900, 400]])
    upper = snapshot(after, [[1_002_100, 400]], [[1_001_900, 100], [1_001_700, 150]])
    for side, limit, book, divisor in (('BUY', 1_000_100, lower, 499), ('SELL', 999_900, upper, 501)):
        _, c = case(side + '_improvement_Ma_ne_M0', side, 200, limit, book)
        assert tuple(c[n] for n in COST_DOLLAR[:4]) == (-40, 2, 2, -36)
        assert c['slippage_bps_arrival'] == F(1000, divisor)
        assert c['depth_bps_arrival'] == F(500, divisor)
        assert c['movement_bps_signal'] == -20 and c['spread_bps_signal'] == c['depth_bps_signal'] == 1

    missing = snapshot(before, [], [], row=None, time_ps=None, age_ps=None, status='UNKNOWN', reason='NO_PREVIOUS')
    stale = snapshot(after, [], [], age=60*NANO*1000+1, status='UNKNOWN', reason='STALE')
    for label, args in (('unavailable_signal', ('BUY', 20, '', arrival, missing)),
                        ('unavailable_arrival', ('BUY', 20, 1_000_100, stale))):
        fill, cost = case(label, *args)
        assert fill['reason'] == ('SIGNAL' if label.endswith('signal') else 'ARRIVAL')
        assert all(fill[n] == '' for n in FILL_COLUMNS[2:7])
        assert all(cost[n] == '' for n in (*COST_DOLLAR, *COST_RATIO))

    # Acceptance includes the 60 second edge and the last picosecond before the bound
    validate(snapshot(after, ask, bid, age=60*NANO*1000), 'TEST', after)
    validate(snapshot(after, ask, bid, age=1), 'TEST', after)
    validate(stale, 'TEST', after)
    clock = {
        'equal_bound': snapshot(after, ask, bid, age=0),
        'one_ps_future': snapshot(after, ask, bid, age=-1),
        'one_ps_stale_as_OK': snapshot(after, ask, bid, age=60*NANO*1000+1),
        'wrong_side': snapshot(after, bid, ask),
        'misordered': snapshot(after, ask[::-1], bid),
        'dummy_level': snapshot(after, [[9_999_999_999, 100]], bid),
        'no_previous_with_row': snapshot(after, [], [], status='UNKNOWN', reason='NO_PREVIOUS'),
    }
    for name, book in clock.items():
        try:
            validate(book, 'TEST', after)
        except ValueError:
            checks[name] = {'status': 'REJECTED_AS_EXPECTED'}
        else:
            raise AssertionError(name)
    # Reverse the scenario order to expose any consumption of shared depth
    begin, end = deepcopy(signal), deepcopy(arrival)
    for count, limit in ((300, 1_000_400), (100, 1_000_300), (200, 1_000_300), (300, 1_000_400)):
        fill, _ = case('independent_alternatives', 'BUY', count, limit)
        assert fill['visible_shares'] == min(count, 250)
    assert (signal, arrival) == (begin, end)
    checks['independent_alternatives'] = {'status': 'PASS'}
    return checks


def publication(run_path, work):
    publish = runpy.run_path(str(run_path))['publish']
    original_bytes = Path.write_bytes
    original_text = Path.write_text
    found = {}
    for failing in ('fills.csv', 'costs.csv', 'summary.json', 'rename'):
        folder = work / ('publish-' + failing)
        folder.mkdir()
        dst = folder / 'output'

        def write_bytes(path, data):
            if path.name == failing:
                original_bytes(path, data[:5])
                raise OSError('synthetic write failure')
            return original_bytes(path, data)

        def write_text(path, data, *args, **kwargs):
            if path.name == failing:
                original_text(path, data[:5], *args, **kwargs)
                raise OSError('synthetic write failure')
            return original_text(path, data, *args, **kwargs)

        try:
            if failing == 'rename':
                with patch.object(Path, 'rename', side_effect=OSError('synthetic rename failure')):
                    publish(dst, [], [], {'status': 'PASS'})
            else:
                with patch.object(Path, 'write_bytes', write_bytes), patch.object(Path, 'write_text', write_text):
                    publish(dst, [], [], {'status': 'PASS'})
        except OSError:
            assert not list(folder.iterdir()), failing
            found[failing] = 'REJECTED_NO_OUTPUT_OR_STAGING'
        else:
            raise AssertionError(failing)
    return found


def review(run_path, inputs, kit):
    executions, books = keyset(inputs, kit)
    expected = {}
    for case, row in executions.items():
        sym = row['symbol']
        expected[case] = oracle(row, books[sym, int(row['signal_ns'])], books[sym, int(row['arrival_ns'])])
    statuses = Counter(r[0]['status'] for r in expected.values())
    assert sum(statuses.values()) == 2592
    adverse = sum(r[1]['pre_fee_usd'] < 0 for r in expected.values() if r[1]['pre_fee_usd'] != '')
    with tempfile.TemporaryDirectory(prefix='r23-independent-') as name:
        work = Path(name)
        actual = work / 'full'
        run = invoke(run_path, inputs, actual)
        assert run.returncode == 0 and not run.stderr
        summary = json.loads((actual / 'summary.json').read_text())
        assert summary['status'] == 'PASS' and summary['case_status'] == statuses and summary['cases_known'] == 2592
        hashes = output(actual, expected)
        # Adjust a single saved signal limit by one cent, leaving the trusted kit unchanged
        altered = work / 'mutated_input'
        shutil.copytree(inputs, altered)
        file = altered / 'INTC/orders.csv'
        lines = file.read_bytes().splitlines(keepends=True)
        row, value = lines[1].rstrip(b'\n').rsplit(b',', 1)
        lines[1] = row + b',' + str(int(value) + 100).encode() + b'\n'
        file.write_bytes(b''.join(lines))
        bad_out = work / 'rejected'
        result = invoke(run_path, altered, bad_out)
        assert result.returncode == 2
        bad_summary = json.loads((bad_out / 'summary.json').read_text())
        assert bad_summary['status'] == 'STOP' and bad_summary['cases_known'] == 1728
        assert bad_summary['issues'] == [{'status': 'STOP', 'symbol': 'INTC', 'reason': 'INTC: orders SHA-256'}]
        assert not (bad_out / 'fills.csv').exists() and not (bad_out / 'costs.csv').exists()
        output(bad_out, {k: v for k, v in expected.items() if not k.startswith('INTC-')}, 'partial_')
        # Unavailable symbol with two independently usable inputs
        shutil.rmtree(altered / 'INTC')
        missing = work / 'missing'
        result = invoke(run_path, altered, missing)
        assert result.returncode == 2
        report = json.loads((missing / 'summary.json').read_text())
        assert report['status'] == 'STOP' and report['cases_known'] == 1728
        assert len(report['issues']) == 1 and report['issues'][0]['symbol'] == 'INTC'
        assert not (missing / 'fills.csv').exists() and not (missing / 'costs.csv').exists()
        output(missing, {k: v for k, v in expected.items() if not k.startswith('INTC-')}, 'partial_')
        publish_checks = publication(run_path, work)
    return {'status': 'PASS', 'candidate_sha256': digest(run_path), 'kit_sha256': digest(kit),
            'archive': {'case_ids': len(expected), 'order_ids': 864, 'snapshots': len(books),
                        'matched_output_sha256': hashes, 'case_status': dict(statuses),
                        'better_than_signal_mid_before_fee': adverse},
            'substitution': {'change': 'INTC single limit +1 cent under original kit',
                             'status': 'STOP', 'known_cases_unchanged': 1728},
            'missing_symbol': {'status': 'STOP', 'known_cases_unchanged': 1728},
            'publication_failures': publish_checks,
            'synthetic': artificial(run_path),
            'scope': 'Prepared snapshots and independent IOC alternatives on 2012-06-21; raw feed and execution evidence outside review'}


if __name__ == '__main__':
    args = list(map(Path, sys.argv[1:]))
    if len(args) == 1:
        here = Path(__file__).resolve().parent
        args = [here / 'run.py', args[0], here.parents[1] / 'kit.csv']
    if len(args) != 3:
        raise SystemExit('usage: independent_review.py INPUT_DIR (or RUN_PY INPUT_DIR HQ_KIT_CSV)')
    print(json.dumps(review(*map(Path.resolve, args)), sort_keys=True, indent=2))
