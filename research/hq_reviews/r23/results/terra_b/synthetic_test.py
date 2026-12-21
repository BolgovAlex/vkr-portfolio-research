#!/usr/bin/env python3
"""Независимые искусственные проверки исполнения и издержек R23 Terra B"""
import copy
import csv
from fractions import Fraction
import hashlib
import importlib.util
import io
import itertools
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SIGNAL_NS = 36_000_000_000_000
SECOND_PS = 10**12
SYMBOL = 'AMZN'
FIELDS = ('case_id', 'status', 'visible_shares', 'unfilled_visible',
          'gross_usd', 'fee_usd', 'vwap_usd', 'reason')
COST_USD = ('movement_usd', 'spread_usd', 'depth_usd', 'pre_fee_usd', 'fee_usd', 'total_usd')
COST_BPS = ('movement_bps_signal', 'spread_bps_signal', 'depth_bps_signal',
            'fee_bps_signal', 'total_bps_signal', 'slippage_bps_arrival', 'depth_bps_arrival')
BASE_ASKS = [[1000100, 100], [1000300, 150]]
BASE_BIDS = [[999900, 100], [999700, 150]]


def load_module():
    spec = importlib.util.spec_from_file_location('r23_terra_b_candidate', HERE / 'run.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def book(bound, asks=BASE_ASKS, bids=BASE_BIDS, age_ps=2_000_000_000):
    return {'symbol': SYMBOL, 'bound_ns': bound, 'row': 42,
            'time_ps': bound * 1000 - age_ps, 'age_ps': age_ps,
            'asks': copy.deepcopy(asks), 'bids': copy.deepcopy(bids),
            'status': 'OK', 'reason': ''}


def unknown_book(bound, reason='NO_PREVIOUS'):
    has_previous = reason != 'NO_PREVIOUS'
    return {'symbol': SYMBOL, 'bound_ns': bound, 'row': 42 if has_previous else None,
            'time_ps': bound * 1000 - 2_000_000_000 if has_previous else None,
            'age_ps': 2_000_000_000 if has_previous else None, 'asks': [], 'bids': [],
            'status': 'UNKNOWN', 'reason': reason}


def order(side, shares, limit, delay=0, label='SYN'):
    order_id = f'{label}-{side}-{shares}'
    return {'case_id': f'{order_id}-{delay}', 'order_id': order_id,
            'symbol': SYMBOL, 'signal_ns': SIGNAL_NS,
            'arrival_ns': SIGNAL_NS + delay * 10**6, 'delay_ms': delay,
            'side': side, 'shares': shares, 'offset_bp': 0, 'limit_1e4': limit}


def equal(actual, expected, label):
    if expected == '':
        require(actual == '', f'{label}: ожидается пустое значение, получено {actual!r}')
    elif isinstance(expected, str) and expected in ('FULL', 'PARTIAL', 'REJECT', 'UNKNOWN',
                                                     'DEPTH', 'SIGNAL', 'ARRIVAL', 'COMPLETE',
                                                     'VISIBLE_ONLY', 'UNAVAILABLE'):
        require(actual == expected, f'{label}: {actual!r} != {expected!r}')
    else:
        try:
            observed = Fraction(str(actual))
        except (ValueError, TypeError, ZeroDivisionError):
            raise AssertionError(f'{label}: нерациональное значение {actual!r}')
        require(observed == Fraction(str(expected)), f'{label}: {observed} != {expected}')


def check_row(row, expected, prefix):
    for field, value in expected.items():
        require(field in row, f'{prefix}: отсутствует {field}')
        equal(row[field], value, f'{prefix}.{field}')


def call(module, ticket, signal=None, arrival=None):
    signal = signal if signal is not None else book(ticket['signal_ns'])
    arrival = arrival if arrival is not None else book(ticket['arrival_ns'])
    fill, cost = module.execute_case(ticket, signal, arrival)
    require(set(fill) == set(FIELDS), f'схема fills: {set(fill) ^ set(FIELDS)}')
    require(fill['case_id'] == ticket['case_id'] and cost['case_id'] == ticket['case_id'], 'неверный case_id')
    return fill, cost


def buy_200(module):
    fill, cost = call(module, order('BUY', 200, 1000300))
    check_row(fill, {'status': 'FULL', 'visible_shares': 200, 'unfilled_visible': 0,
                     'gross_usd': 20004, 'fee_usd': '6.0012', 'vwap_usd': '100.02', 'reason': ''}, 'fill')
    check_row(cost, {'status': 'FULL', 'reason': '', 'scope': 'COMPLETE', 'movement_usd': 0,
                     'spread_usd': 2, 'depth_usd': 2, 'pre_fee_usd': 4, 'fee_usd': '6.0012',
                     'total_usd': '10.0012', 'movement_bps_signal': 0, 'spread_bps_signal': 1,
                     'depth_bps_signal': 1, 'fee_bps_signal': '3.0006', 'total_bps_signal': '5.0006',
                     'slippage_bps_arrival': 2, 'depth_bps_arrival': 1}, 'cost')


def sell_200(module):
    fill, cost = call(module, order('SELL', 200, 999700))
    check_row(fill, {'status': 'FULL', 'visible_shares': 200, 'unfilled_visible': 0,
                     'gross_usd': 19996, 'fee_usd': '5.9988', 'vwap_usd': '99.98', 'reason': ''}, 'fill')
    check_row(cost, {'status': 'FULL', 'reason': '', 'scope': 'COMPLETE', 'movement_usd': 0,
                     'spread_usd': 2, 'depth_usd': 2, 'pre_fee_usd': 4, 'fee_usd': '5.9988',
                     'total_usd': '9.9988', 'movement_bps_signal': 0, 'spread_bps_signal': 1,
                     'depth_bps_signal': 1, 'fee_bps_signal': '2.9994', 'total_bps_signal': '4.9994',
                     'slippage_bps_arrival': 2, 'depth_bps_arrival': 1}, 'cost')


def exact_boundary_and_depth(module):
    for side, exact_limit, outside_limit in (('BUY', 1000300, 1000400), ('SELL', 999700, 999600)):
        filled, known = call(module, order(side, 300, exact_limit))
        uncertain_fill, visible = call(module, order(side, 300, outside_limit))
        check_row(filled, {'status': 'PARTIAL', 'visible_shares': 250, 'unfilled_visible': 50, 'reason': ''}, side)
        check_row(uncertain_fill, {'status': 'UNKNOWN', 'visible_shares': 250, 'unfilled_visible': 50,
                                   'reason': 'DEPTH'}, side)
        check_row(known, {'status': 'PARTIAL', 'scope': 'COMPLETE', 'reason': ''}, side)
        check_row(visible, {'status': 'UNKNOWN', 'scope': 'VISIBLE_ONLY', 'reason': 'DEPTH'}, side)
        for field in ('gross_usd', 'fee_usd', 'vwap_usd'):
            equal(uncertain_fill[field], filled[field], side + '.' + field)
        for field in COST_USD + COST_BPS:
            equal(visible[field], known[field], side + '.' + field)


def zero_reject(module):
    for side, limit in (('BUY', 1000000), ('SELL', 1000000)):
        fill, cost = call(module, order(side, 300, limit))
        check_row(fill, {'status': 'REJECT', 'visible_shares': 0, 'unfilled_visible': 300,
                         'gross_usd': 0, 'fee_usd': 0, 'vwap_usd': '', 'reason': ''}, side)
        check_row(cost, {'status': 'REJECT', 'scope': 'COMPLETE', 'reason': '',
                         **{name: 0 for name in COST_USD}, **{name: '' for name in COST_BPS}}, side)


def improvement_buy_different_denominators(module):
    ticket = order('BUY', 200, 1000100, delay=100)
    arrival = book(ticket['arrival_ns'], [[998100, 100], [998300, 150]], [[997900, 100]])
    fill, cost = call(module, ticket, arrival=arrival)
    check_row(fill, {'status': 'FULL', 'visible_shares': 200, 'unfilled_visible': 0,
                     'gross_usd': 19964, 'fee_usd': '5.9892', 'vwap_usd': '99.82'}, 'buy')
    check_row(cost, {'scope': 'COMPLETE', 'movement_usd': -40, 'spread_usd': 2,
                     'depth_usd': 2, 'pre_fee_usd': -36, 'fee_usd': '5.9892', 'total_usd': '-30.0108',
                     'movement_bps_signal': -20, 'spread_bps_signal': 1, 'depth_bps_signal': 1,
                     'fee_bps_signal': '2.9946', 'total_bps_signal': '-15.0054',
                     'slippage_bps_arrival': Fraction(1000, 499), 'depth_bps_arrival': Fraction(500, 499)}, 'buy')


def improvement_sell_different_denominators(module):
    ticket = order('SELL', 200, 999900, delay=100)
    arrival = book(ticket['arrival_ns'], [[1002100, 100]], [[1001900, 100], [1001700, 150]])
    fill, cost = call(module, ticket, arrival=arrival)
    check_row(fill, {'status': 'FULL', 'visible_shares': 200, 'unfilled_visible': 0,
                     'gross_usd': 20036, 'fee_usd': '6.0108', 'vwap_usd': '100.18'}, 'sell')
    check_row(cost, {'scope': 'COMPLETE', 'movement_usd': -40, 'spread_usd': 2,
                     'depth_usd': 2, 'pre_fee_usd': -36, 'fee_usd': '6.0108', 'total_usd': '-29.9892',
                     'movement_bps_signal': -20, 'spread_bps_signal': 1, 'depth_bps_signal': 1,
                     'fee_bps_signal': '3.0054', 'total_bps_signal': '-14.9946',
                     'slippage_bps_arrival': Fraction(1000, 501), 'depth_bps_arrival': Fraction(500, 501)}, 'sell')


def improvement_unknown_visible_part(module):
    ticket = order('BUY', 300, 1000100, delay=100)
    arrival = book(ticket['arrival_ns'], [[998100, 100], [998300, 150]], [[997900, 100]])
    fill, cost = call(module, ticket, arrival=arrival)
    check_row(fill, {'status': 'UNKNOWN', 'reason': 'DEPTH', 'visible_shares': 250,
                     'unfilled_visible': 50, 'gross_usd': '24955.5', 'fee_usd': '7.48665',
                     'vwap_usd': '99.822'}, 'visible')
    check_row(cost, {'status': 'UNKNOWN', 'reason': 'DEPTH', 'scope': 'VISIBLE_ONLY',
                     'movement_usd': -50, 'spread_usd': '2.5', 'depth_usd': 3,
                     'pre_fee_usd': '-44.5', 'fee_usd': '7.48665', 'total_usd': '-37.01335',
                     'movement_bps_signal': -20, 'spread_bps_signal': 1, 'depth_bps_signal': '1.2',
                     'fee_bps_signal': '2.99466', 'total_bps_signal': '-14.80534',
                     'slippage_bps_arrival': Fraction(1100, 499), 'depth_bps_arrival': Fraction(600, 499)}, 'visible')


def missing_snapshot(module):
    ticket = order('BUY', 200, 1000300, delay=100)
    cases = [('SIGNAL', {**ticket, 'limit_1e4': ''}, unknown_book(ticket['signal_ns']), book(ticket['arrival_ns'])),
             ('ARRIVAL', ticket, book(ticket['signal_ns']), unknown_book(ticket['arrival_ns'], 'HALTED'))]
    for reason, selected, signal, arrival in cases:
        fill, cost = call(module, selected, signal, arrival)
        check_row(fill, {'status': 'UNKNOWN', 'reason': reason,
                         **{name: '' for name in ('visible_shares', 'unfilled_visible', 'gross_usd', 'fee_usd', 'vwap_usd')}}, reason)
        check_row(cost, {'status': 'UNKNOWN', 'reason': reason, 'scope': 'UNAVAILABLE',
                         **{name: '' for name in COST_USD + COST_BPS}}, reason)


def unrounded_fractional_midpoint(module):
    ticket = order('BUY', 3, 1000101)
    snap = book(ticket['signal_ns'], [[1000101, 3]], [[999900, 100]])
    fill, cost = call(module, ticket, snap, snap)
    check_row(fill, {'status': 'FULL', 'visible_shares': 3, 'unfilled_visible': 0,
                     'gross_usd': '300.0303', 'fee_usd': '0.09000909', 'vwap_usd': '100.0101'}, 'fraction')
    check_row(cost, {'movement_usd': 0, 'spread_usd': '0.03015', 'depth_usd': 0,
                     'pre_fee_usd': '0.03015', 'fee_usd': '0.09000909', 'total_usd': '0.12015909',
                     'spread_bps_signal': Fraction(2010000, 2000001),
                     'slippage_bps_arrival': Fraction(2010000, 2000001)}, 'fraction')


def same_level_monotonicity(module):
    for side, limit, sign in (('BUY', 1000300, 1), ('SELL', 999700, -1)):
        prior = None
        for quantity in (1, 100, 101, 149, 150, 200, 249, 250):
            fill, _ = call(module, order(side, quantity, limit))
            equal(fill['status'], 'FULL', side)
            current = Fraction(str(fill['vwap_usd']))
            if prior is not None:
                require(sign * (current - prior) >= 0, f'{side}: VWAP изменился в неправильном направлении')
            prior = current


def independent_delays_no_mutation(module):
    orders = [order('BUY', 200, 1000300, delay=delay, label='same') for delay in (0, 100, 1000)]
    signal = book(SIGNAL_NS)
    snapshots = [book(item['arrival_ns']) for item in orders]
    before = copy.deepcopy((orders, signal, snapshots))
    forward = [call(module, item, signal, snap) for item, snap in zip(orders, snapshots)]
    reverse = [call(module, item, signal, snap) for item, snap in reversed(list(zip(orders, snapshots)))][::-1]
    require(forward == reverse, 'порядок альтернатив изменил результат')
    require((orders, signal, snapshots) == before, 'альтернативы изменили снимок или заявку')
    require(len({item['order_id'] for item in orders}) == 1, 'разные order_id')
    require(len({item['limit_1e4'] for item in orders}) == 1, 'лимит изменился при задержке')
    for fill, _ in forward:
        equal(fill['visible_shares'], 200, 'независимая видимая ликвидность')


def delay_keeps_signal_limit(module):
    orders = [order('BUY', 100, 1000100, delay=delay, label='fixed') for delay in (0, 100, 1000)]
    signal = book(SIGNAL_NS)
    arrivals = [book(orders[0]['arrival_ns']),
                book(orders[1]['arrival_ns'], [[1000200, 100]], [[1000000, 100]]),
                book(orders[2]['arrival_ns'], [[1000000, 100]], [[999800, 100]])]
    before = copy.deepcopy((orders, signal, arrivals))
    forward = [call(module, ticket, signal, arrival) for ticket, arrival in zip(orders, arrivals)]
    reverse = [call(module, ticket, signal, arrival)
               for ticket, arrival in reversed(list(zip(orders, arrivals)))][::-1]
    require(forward == reverse and (orders, signal, arrivals) == before, 'альтернативы изменили состояние')
    require([fill['status'] for fill, _ in forward] == ['FULL', 'REJECT', 'FULL'],
            'лимит сигнала изменился при задержке')
    equal(forward[1][0]['visible_shares'], 0, 'отказ при ухудшении цены')
    equal(forward[2][1]['movement_usd'], -1, 'движение цены при улучшении')


def synthetic_release_grid(module):
    # Полностью выдуманные снимки и заявки используются только во временной папке
    seconds = list(range(36000, 55801, 1800))
    delays, sides, sizes, offsets = (0, 100, 1000), ('BUY', 'SELL'), (100, 500, 2000, 10000), (0, 10, 100)
    snapshots = [book(sec * 10**9 + delay * 10**6) for sec in seconds for delay in delays]
    orders = []
    for sec, side, size, offset, delay in itertools.product(seconds, sides, sizes, offsets, delays):
        order_id = f'{SYMBOL}-{sec}-{side}-{size}-{offset}'
        best = BASE_ASKS[0][0] if side == 'BUY' else BASE_BIDS[0][0]
        limit = (best * (10000 + offset) // 1_000_000 * 100 if side == 'BUY'
                 else (best * (10000 - offset) + 999_999) // 1_000_000 * 100)
        orders.append({'case_id': f'{order_id}-{delay}', 'order_id': order_id, 'symbol': SYMBOL,
                       'signal_ns': sec * 10**9, 'arrival_ns': sec * 10**9 + delay * 10**6,
                       'delay_ms': delay, 'side': side, 'shares': size, 'offset_bp': offset,
                       'limit_1e4': limit})
    fields = ('case_id', 'order_id', 'symbol', 'signal_ns', 'arrival_ns', 'delay_ms',
              'side', 'shares', 'offset_bp', 'limit_1e4')
    require(len(orders) == 864 and len({row['case_id'] for row in orders}) == 864, 'искусственная сетка')
    require(len(snapshots) == 36, 'искусственные границы')

    def save(root, submitted, observed):
        folder = root / SYMBOL
        folder.mkdir(parents=True, exist_ok=True)
        output = io.StringIO(newline='')
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(submitted)
        order_raw = output.getvalue().encode('utf-8')
        snap_raw = (''.join(json.dumps(item, sort_keys=True, separators=(',', ':')) + '\n'
                            for item in observed)).encode('utf-8')
        (folder / 'orders.csv').write_bytes(order_raw)
        (folder / 'snapshots.jsonl').write_bytes(snap_raw)
        return {'orders_sha256': hashlib.sha256(order_raw).hexdigest(),
                'snapshots_sha256': hashlib.sha256(snap_raw).hexdigest(),
                'snapshots': '36', 'ok': '36', 'cases': '864'}

    def indexed(rows):
        result = {row['case_id']: row for row in rows}
        require(len(result) == len(rows), 'дублирован выходной ключ')
        return result

    def rejected(root, label, submitted, observed, old_manifest=None):
        manifest = save(root, submitted, observed)
        try:
            module.load_symbol(root, SYMBOL, old_manifest or manifest)
        except ValueError:
            return
        raise AssertionError('не обнаружена подмена релиза: ' + label)

    with TemporaryDirectory(prefix='r23-synthetic-grid-') as name:
        root = Path(name)
        original_manifest = save(root, orders, snapshots)
        fills, costs = module.load_symbol(root, SYMBOL, original_manifest)
        original_fills, original_costs = indexed(fills), indexed(costs)
        require(len(original_fills) == len(original_costs) == 864, 'неполный искусственный выпуск')
        equal(original_fills['AMZN-36000-BUY-100-0-0']['status'], 'FULL', 'best level')
        equal(original_fills['AMZN-36000-BUY-500-0-0']['status'], 'PARTIAL', 'limit stop')
        equal(original_fills['AMZN-36000-BUY-500-100-0']['status'], 'UNKNOWN', 'depth stop')
        reverse_manifest = save(root, orders[::-1], snapshots[::-1])
        reverse_fills, reverse_costs = module.load_symbol(root, SYMBOL, reverse_manifest)
        require(indexed(reverse_fills) == original_fills and indexed(reverse_costs) == original_costs,
                'перестановка входов изменила результаты')

        changed = copy.deepcopy(orders)
        changed[0]['limit_1e4'] += 100
        rejected(root, 'hash', changed, snapshots, original_manifest)
        rejected(root, 'limit with updated hash', changed, snapshots)
        duplicate = copy.deepcopy(orders)
        duplicate[-1] = copy.deepcopy(duplicate[0])
        rejected(root, 'duplicate case', duplicate, snapshots)
        rejected(root, 'missing case', orders[:-1], snapshots)
        changed = copy.deepcopy(orders)
        changed[0]['side'] = 'SELL'
        rejected(root, 'side', changed, snapshots)
        changed_snapshots = copy.deepcopy(snapshots)
        changed_snapshots[0]['asks'].reverse()
        rejected(root, 'level order', orders, changed_snapshots)
        duplicate_snapshots = copy.deepcopy(snapshots)
        duplicate_snapshots[-1] = copy.deepcopy(duplicate_snapshots[0])
        rejected(root, 'duplicate bound', orders, duplicate_snapshots)


def valid_time_boundaries(module):
    for age in (1, 60 * SECOND_PS - 1, 60 * SECOND_PS):
        snap = book(SIGNAL_NS, age_ps=age)
        require(module.validate_snapshot(snap, SYMBOL, SIGNAL_NS) is None, f'валидный возраст {age}')


def invalid_snapshot_mutations(module):
    mutations = {
        'strict_bound': lambda x: x.update(time_ps=SIGNAL_NS * 1000, age_ps=0),
        'stale_one_ps': lambda x: x.update(time_ps=SIGNAL_NS * 1000 - 60 * SECOND_PS - 1, age_ps=60 * SECOND_PS + 1),
        'inconsistent_age': lambda x: x.update(age_ps=x['age_ps'] + 1),
        'wrong_symbol': lambda x: x.update(symbol='INTC'),
        'wrong_bound': lambda x: x.update(bound_ns=SIGNAL_NS + 1),
        'ask_order': lambda x: x['asks'].reverse(),
        'bid_order': lambda x: x['bids'].reverse(),
        'zero_size': lambda x: x['asks'][0].__setitem__(1, 0),
        'locked': lambda x: x['bids'][0].__setitem__(0, x['asks'][0][0]),
        'no_previous_with_row': lambda x: x.update(status='UNKNOWN', reason='NO_PREVIOUS', asks=[], bids=[]),
        'stale_with_fresh_time': lambda x: x.update(status='UNKNOWN', reason='STALE', asks=[], bids=[]),
        'unknown_with_levels': lambda x: x.update(status='UNKNOWN', reason='HALTED'),
    }
    for name, change in mutations.items():
        snap = book(SIGNAL_NS)
        change(snap)
        try:
            module.validate_snapshot(snap, SYMBOL, SIGNAL_NS)
        except ValueError:
            continue
        raise AssertionError('не обнаружена подмена снимка: ' + name)


def main():
    module = load_module()
    checks = {}
    cases = (buy_200, sell_200, exact_boundary_and_depth, zero_reject,
             improvement_buy_different_denominators, improvement_sell_different_denominators,
             improvement_unknown_visible_part, missing_snapshot, unrounded_fractional_midpoint,
             same_level_monotonicity, independent_delays_no_mutation, delay_keeps_signal_limit,
             synthetic_release_grid, valid_time_boundaries,
             invalid_snapshot_mutations)
    for case in cases:
        try:
            case(module)
            checks[case.__name__] = {'status': 'PASS'}
        except Exception as error:
            checks[case.__name__] = {'status': 'FAIL', 'reason': type(error).__name__ + ': ' + str(error)}
    failures = sum(item['status'] != 'PASS' for item in checks.values())
    print(json.dumps({'status': 'FAIL' if failures else 'PASS', 'synthetic_only': True,
                      'checks': checks}, ensure_ascii=False, sort_keys=True))
    if failures:
        sys.exit(1)


if __name__ == '__main__':
    main()
