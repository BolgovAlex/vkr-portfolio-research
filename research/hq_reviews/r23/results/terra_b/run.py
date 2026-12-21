#!/usr/bin/env python3
"""R23 Terra B: независимый IOC и точное разложение издержек"""
import csv
from collections import Counter
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

SYMBOLS = ('AMZN', 'INTC', 'MSFT')
SIGNALS = range(36000, 55801, 1800)
SIDES = ('BUY', 'SELL')
SIZES = (100, 500, 2000, 10000)
OFFSETS = (0, 10, 100)
DELAYS = (0, 100, 1000)
NS, PS = 10**9, 1000
MAX_AGE = 60 * NS * PS
KIT_SHA256 = '88576ce9691d83f194c545c77fa07a223f50172e2daa9a42eb438ffa25e8707b'
ORDER_FIELDS = ('case_id', 'order_id', 'symbol', 'signal_ns', 'arrival_ns', 'delay_ms',
                'side', 'shares', 'offset_bp', 'limit_1e4')
SNAPSHOT_FIELDS = {'symbol', 'bound_ns', 'row', 'time_ps', 'age_ps', 'asks', 'bids', 'status', 'reason'}
FILL_FIELDS = ('case_id', 'status', 'visible_shares', 'unfilled_visible', 'gross_usd', 'fee_usd', 'vwap_usd', 'reason')
COST_FIELDS = ('case_id', 'status', 'reason', 'scope', 'visible_shares', 'unfilled_visible',
               'movement_usd', 'spread_usd', 'depth_usd', 'pre_fee_usd', 'fee_usd', 'total_usd',
               'movement_bps_signal', 'spread_bps_signal', 'depth_bps_signal', 'fee_bps_signal', 'total_bps_signal',
               'slippage_bps_arrival', 'depth_bps_arrival')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def integer(value, name, minimum=0):
    if isinstance(value, bool):
        raise ValueError(name + ': expected integer')
    raw = str(value)
    require(re.fullmatch(r'0|[1-9][0-9]*', raw) is not None, name + ': expected unsigned integer')
    result = int(raw)
    require(result >= minimum, name + ': below minimum')
    return result


def exact(value):
    if value == 0:
        return '0'
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        return str(value)
    scale = max(twos, fives)
    digits = str(abs(value.numerator) * (10**scale // value.denominator)).rjust(scale + 1, '0')
    sign = '-' if value < 0 else ''
    return sign + (digits if not scale else digits[:-scale] + '.' + digits[-scale:].rstrip('0')).rstrip('.')


def validate_snapshot(snapshot, expected_symbol, expected_bound):
    require(isinstance(snapshot, dict) and set(snapshot) == SNAPSHOT_FIELDS, 'snapshot: schema')
    require(snapshot['symbol'] == expected_symbol, 'snapshot: symbol')
    bound = integer(snapshot['bound_ns'], 'bound_ns')
    require(bound == integer(expected_bound, 'expected_bound'), 'snapshot: bound')
    status, reason = snapshot['status'], snapshot['reason']
    require(status in ('OK', 'UNKNOWN'), 'snapshot: status')
    if snapshot['row'] is None:
        require(status == 'UNKNOWN' and reason == 'NO_PREVIOUS' and snapshot['time_ps'] is None
                and snapshot['age_ps'] is None, 'snapshot: no previous')
    else:
        integer(snapshot['row'], 'row', 1)
        t = integer(snapshot['time_ps'], 'time_ps')
        age = integer(snapshot['age_ps'], 'age_ps', 1)
        require(t < bound * PS and age == bound * PS - t, 'snapshot: time or age')
    if status == 'UNKNOWN':
        require(reason in ('NO_PREVIOUS', 'HALTED', 'STALE', 'EMPTY_SIDE', 'LOCKED_OR_CROSSED'), 'snapshot: reason')
        require(snapshot['asks'] == [] and snapshot['bids'] == [], 'snapshot: unknown levels')
        require((reason == 'NO_PREVIOUS') == (snapshot['row'] is None), 'snapshot: previous row inconsistent')
        if reason == 'STALE':
            require(snapshot['age_ps'] is not None and integer(snapshot['age_ps'], 'age_ps') > MAX_AGE, 'snapshot: stale')
        return
    require(reason == '' and snapshot['row'] is not None and integer(snapshot['age_ps'], 'age_ps') <= MAX_AGE,
            'snapshot: unavailable or stale')
    for side, direction in (('asks', 1), ('bids', -1)):
        levels = snapshot[side]
        require(isinstance(levels, list) and 1 <= len(levels) <= 10, 'snapshot: side depth')
        previous = None
        for pair in levels:
            require(isinstance(pair, (list, tuple)) and len(pair) == 2, 'snapshot: level schema')
            price, size = integer(pair[0], 'price', 1), integer(pair[1], 'size', 1)
            require(price < 9999999999, 'snapshot: dummy price')
            require(previous is None or direction * (price - previous) > 0, 'snapshot: level order')
            previous = price
    require(integer(snapshot['bids'][0][0], 'best bid') < integer(snapshot['asks'][0][0], 'best ask'),
            'snapshot: locked or crossed')


def execute_case(order, signal, arrival):
    case = str(order['case_id'])
    symbol = str(order['symbol'])
    signal_ns = integer(order['signal_ns'], 'signal_ns')
    arrival_ns = integer(order['arrival_ns'], 'arrival_ns')
    validate_snapshot(signal, symbol, signal_ns)
    validate_snapshot(arrival, symbol, arrival_ns)
    side, qty = order['side'], integer(order['shares'], 'shares', 1)
    require(side in SIDES and arrival_ns >= signal_ns, 'order: side or time')
    fill = dict.fromkeys(FILL_FIELDS, '')
    cost = dict.fromkeys(COST_FIELDS, '')
    fill['case_id'] = cost['case_id'] = case
    if signal['status'] != 'OK' or arrival['status'] != 'OK':
        reason = 'SIGNAL' if signal['status'] != 'OK' else 'ARRIVAL'
        fill.update(status='UNKNOWN', reason=reason)
        cost.update(status='UNKNOWN', reason=reason, scope='UNAVAILABLE')
        return fill, cost
    limit = integer(order['limit_1e4'], 'limit_1e4', 1)
    d = 1 if side == 'BUY' else -1
    levels = arrival['asks'] if d == 1 else arrival['bids']
    executed, gross_units, crossed = 0, 0, False
    for raw_price, raw_available in levels:
        price = integer(raw_price, 'price', 1)
        available = integer(raw_available, 'size', 1)
        if d * (price - limit) > 0:
            crossed = True
            break
        taken = min(qty - executed, available)
        gross_units += taken * price
        executed += taken
        if executed == qty:
            break
    if executed == qty:
        status, reason = 'FULL', ''
    elif executed == 0:
        status, reason = 'REJECT', ''
    elif not crossed and d * (integer(levels[-1][0], 'last price') - limit) < 0:
        status, reason = 'UNKNOWN', 'DEPTH'
    else:
        status, reason = 'PARTIAL', ''
    gross = Fraction(gross_units, 10000)
    fee = gross * Fraction(3, 10000)
    fill.update(status=status, visible_shares=str(executed), unfilled_visible=str(qty - executed),
                gross_usd=exact(gross), fee_usd=exact(fee),
                vwap_usd=exact(gross / executed) if executed else '', reason=reason)
    cost.update(status=status, reason=reason, scope='VISIBLE_ONLY' if reason == 'DEPTH' else 'COMPLETE',
                visible_shares=str(executed), unfilled_visible=str(qty - executed))
    if not executed:
        for name in ('movement_usd', 'spread_usd', 'depth_usd', 'pre_fee_usd', 'fee_usd', 'total_usd'):
            cost[name] = '0'
        return fill, cost
    m0 = Fraction(integer(signal['asks'][0][0], 'signal ask') + integer(signal['bids'][0][0], 'signal bid'), 20000)
    ma = Fraction(integer(arrival['asks'][0][0], 'arrival ask') + integer(arrival['bids'][0][0], 'arrival bid'), 20000)
    best = Fraction(integer(levels[0][0], 'best'), 10000)
    vwap = gross / executed
    movement = executed * d * (ma - m0)
    spread = executed * d * (best - ma)
    depth = executed * d * (vwap - best)
    pre_fee = executed * d * (vwap - m0)
    require(movement + spread + depth == pre_fee, 'cost: additive identity')
    denominator = executed * m0
    values = {'movement_usd': movement, 'spread_usd': spread, 'depth_usd': depth,
              'pre_fee_usd': pre_fee, 'fee_usd': fee, 'total_usd': pre_fee + fee,
              'movement_bps_signal': movement * 10000 / denominator,
              'spread_bps_signal': spread * 10000 / denominator,
              'depth_bps_signal': depth * 10000 / denominator,
              'fee_bps_signal': fee * 10000 / denominator,
              'total_bps_signal': (pre_fee + fee) * 10000 / denominator,
              'slippage_bps_arrival': 10000 * d * (vwap - ma) / ma,
              'depth_bps_arrival': 10000 * d * (vwap - best) / ma}
    cost.update({name: exact(value) for name, value in values.items()})
    return fill, cost


def load_kit():
    raw = Path(__file__).with_name('inputs_kit.csv').read_bytes()
    require(hashlib.sha256(raw).hexdigest() == KIT_SHA256, 'kit: SHA-256')
    rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True))
    require(len(rows) == len(SYMBOLS) and {r['symbol'] for r in rows} == set(SYMBOLS), 'kit: symbols')
    return {row['symbol']: row for row in rows}


def load_symbol(root, symbol, manifest):
    folder = root / symbol
    raw_orders = (folder / 'orders.csv').read_bytes()
    raw_snapshots = (folder / 'snapshots.jsonl').read_bytes()
    require(hashlib.sha256(raw_orders).hexdigest() == manifest['orders_sha256'], symbol + ': orders SHA-256')
    require(hashlib.sha256(raw_snapshots).hexdigest() == manifest['snapshots_sha256'], symbol + ': snapshots SHA-256')
    reader = csv.DictReader(io.StringIO(raw_orders.decode('utf-8-sig'), newline=''), strict=True)
    require(tuple(reader.fieldnames or ()) == ORDER_FIELDS, symbol + ': orders schema')
    orders = []
    for row in reader:
        require(None not in row and all(v is not None for v in row.values()), symbol + ': order row')
        orders.append(row)
    snapshots = {}
    for line in raw_snapshots.decode('utf-8').splitlines():
        snapshot = json.loads(line)
        bound = integer(snapshot.get('bound_ns'), 'bound_ns')
        require(bound not in snapshots, symbol + ': duplicate snapshot')
        validate_snapshot(snapshot, symbol, bound)
        snapshots[bound] = snapshot
    bounds = {s * NS + delay * 10**6 for s in SIGNALS for delay in DELAYS}
    require(set(snapshots) == bounds and len(snapshots) == integer(manifest['snapshots'], 'snapshots'),
            symbol + ': snapshot grid')
    require(sum(s['status'] == 'OK' for s in snapshots.values()) == integer(manifest['ok'], 'ok'), symbol + ': snapshot coverage')
    expected = {(sec, side, size, offset, delay) for sec in SIGNALS for side in SIDES
                for size in SIZES for offset in OFFSETS for delay in DELAYS}
    observed, ids, fills, costs = set(), set(), [], []
    for row in orders:
        signal_ns = integer(row['signal_ns'], 'signal_ns')
        arrival_ns = integer(row['arrival_ns'], 'arrival_ns')
        delay = integer(row['delay_ms'], 'delay_ms')
        size = integer(row['shares'], 'shares', 1)
        offset = integer(row['offset_bp'], 'offset_bp')
        require(signal_ns % NS == 0 and row['symbol'] == symbol, symbol + ': signal or symbol')
        sec, side = signal_ns // NS, row['side']
        grid_key = (sec, side, size, offset, delay)
        require(grid_key in expected and grid_key not in observed, symbol + ': unexpected or duplicate grid key')
        order_id = f'{symbol}-{sec}-{side}-{size}-{offset}'
        require(row['order_id'] == order_id and row['case_id'] == f'{order_id}-{delay}', symbol + ': case id')
        require(row['case_id'] not in ids and arrival_ns == signal_ns + delay * 10**6, symbol + ': case or arrival')
        observed.add(grid_key)
        ids.add(row['case_id'])
        signal = snapshots[signal_ns]
        if signal['status'] == 'OK':
            if side == 'BUY':
                expected_limit = integer(signal['asks'][0][0], 'ask') * (10000 + offset) // 1000000 * 100
            else:
                expected_limit = (integer(signal['bids'][0][0], 'bid') * (10000 - offset) + 999999) // 1000000 * 100
            require(integer(row['limit_1e4'], 'limit_1e4', 1) == expected_limit, symbol + ': signal limit')
        else:
            require(row['limit_1e4'] == '', symbol + ': unavailable signal limit')
        fill, cost = execute_case(row, signal, snapshots[arrival_ns])
        fills.append(fill)
        costs.append(cost)
    require(observed == expected and len(orders) == integer(manifest['cases'], 'cases'), symbol + ': order grid')
    return fills, costs


def table(fields, rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def calculate(root):
    kit = load_kit()
    fills, costs, issues, by_symbol = [], [], [], {}
    for symbol in SYMBOLS:
        try:
            symbol_fills, symbol_costs = load_symbol(root, symbol, kit[symbol])
            fills.extend(symbol_fills)
            costs.extend(symbol_costs)
            by_symbol[symbol] = {'status': 'PASS', 'cases': len(symbol_fills)}
        except (OSError, UnicodeError, csv.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
            issues.append({'status': 'STOP', 'symbol': symbol, 'reason': str(error)})
            by_symbol[symbol] = {'status': 'STOP', 'cases': 0}
    fills.sort(key=lambda row: row['case_id'])
    costs.sort(key=lambda row: row['case_id'])
    require(len({r['case_id'] for r in fills}) == len(fills), 'duplicate output case')
    require([r['case_id'] for r in fills] == [r['case_id'] for r in costs], 'fill and cost keys')
    summary = {'status': 'STOP' if issues else 'PASS', 'scope': 'NASDAQ_2012-06-21_L2_10',
               'symbols': by_symbol, 'cases_known': len(fills), 'case_status': dict(sorted(Counter(r['status'] for r in fills).items())),
               'unknown_reason': dict(sorted(Counter(r['reason'] for r in fills if r['status'] == 'UNKNOWN').items())),
               'interpretation': 'CONDITIONAL_VISIBLE_BOOK_NOT_REAL_EXECUTION', 'issues': issues}
    return fills, costs, summary


def publish(output, fills, costs, summary):
    require(not output.exists() and not output.is_symlink(), 'output already exists')
    staging = Path(tempfile.mkdtemp(prefix='.' + output.name + '.', dir=output.parent))
    try:
        partial = 'partial_' if summary['status'] != 'PASS' else ''
        (staging / (partial + 'fills.csv')).write_bytes(table(FILL_FIELDS, fills))
        (staging / (partial + 'costs.csv')).write_bytes(table(COST_FIELDS, costs))
        (staging / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        require(not output.exists() and not output.is_symlink(), 'output already exists')
        staging.rename(output)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def main():
    require(len(sys.argv) == 3, 'expected INPUT_DIR NEW_OUTPUT_DIR')
    root, output = Path(sys.argv[1]), Path(sys.argv[2])
    fills, costs, summary = calculate(root)
    publish(output, fills, costs, summary)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if summary['status'] == 'PASS' else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, csv.Error, UnicodeError) as error:
        print(json.dumps({'status': 'STOP', 'reason': str(error)}, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
