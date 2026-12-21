#!/usr/bin/env python3
"""R24 Terra B: точные границы затрат и раздельных рядов"""
import csv
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

RATE = F(3, 10000)
MODELS = ('H', 'B', 'M')
DATES = {'2019-12-31': '2020-01-02', '2020-01-31': '2020-02-03'}
RADII = ('0', '1', '10', '100', 'LIMIT')
MODES = ('FULL_CAP', 'FREE_CAP')
PAIRS = (('B', 'H'), ('H', 'M'), ('B', 'M'))
KIT_SHA = '0306f01a57011bef0c5111a5a321121431305c6810d5bae391127f30a6188d2a'
HEADERS = {
    'kit.csv': ('file', 'sha256'),
    'orders.csv': ('model', 'signal', 'execution', 'security_id', 'held', 'close_usd', 'side', 'qty', 'limit_usd', 'archive_fee_usd'),
    'positions.csv': ('model', 'signal', 'execution', 'security_id', 'held', 'close_usd', 'signal_mark_usd'),
    'accounts.csv': ('model', 'signal', 'execution', 'orders', 'signal_nav_usd', 'signal_cash_usd', 'reserved_usd',
                     'payment_after_trades_usd', 'closing_rights_usd', 'archive_cash_usd', 'archive_pending_usd',
                     'archive_equity_usd', 'archive_fee_usd', 'archive_nav_usd'),
}
CONTROL_FIELDS = ('execution', 'security_id', 'side', 'model', 'radius', 'mode', 'qty', 'capacity', 'filled', 'walk_usd', 'gross_usd', 'fee_usd')
METRICS = ('p', 'f', 'total', 'fee_delta', 'price_fee', 'quantity_fee', 'total_delta')
COST_FIELDS = ('signal', 'execution', 'model', 'radius', 'mode', 'position_close_usd', 'base_before_cost_usd',
               'signal_nav_usd', 'archive_fee_usd', 'archive_nav_reconstructed_usd') + tuple(
                   name for metric in METRICS for name in (metric + '_min', metric + '_max', metric + '_min_witness', metric + '_max_witness'))
WITNESS_FIELDS = ('scenario_id', 'signal', 'execution', 'security_id', 'side', 'model', 'radius', 'mode', 'qty', 'max_qty',
                  'close_usd', 'limit_usd', 'bound_deviation_usd', 'capacity', 'zero_prefix', 'tail_deviation_usd', 'filled', 'walk_usd', 'gross_usd', 'fee_usd',
                  'price_fee_delta_usd', 'quantity_fee_delta_usd', 'total_delta_usd')
INDEPENDENT_FIELDS = ('signal', 'execution', 'pair', 'radius', 'mode', 'x', 'y', 'x_position_close_usd', 'y_position_close_usd',
                      'x_signal_nav_usd', 'y_signal_nav_usd', 'archive_difference_bps', 'lower_bps', 'upper_bps',
                      'lower_x_witness', 'lower_y_witness', 'upper_x_witness', 'upper_y_witness', 'scope')
POSITION_FIELDS = ('model', 'signal', 'execution', 'position_close_usd', 'position_signal_usd')


class Problem(Exception):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.detail = {'status': status, 'key': key, 'reason': reason}


def require(condition, key, reason, status='STOP'):
    if not condition:
        raise Problem(status, key, reason)


def amount(value, key, field, positive=False):
    require(value not in ('', None, 'UNKNOWN'), key, field + ': missing', 'UNKNOWN')
    try:
        result = F(value)
    except (ValueError, ZeroDivisionError, TypeError):
        raise Problem('STOP', key, field + ': invalid exact amount')
    require(result > 0 if positive else result >= 0, key, field + ': invalid sign')
    return result


def integer(value, key, field, positive=False):
    raw = str(value)
    require(re.fullmatch(r'0|[1-9][0-9]*', raw) is not None, key, field + ': invalid integer')
    result = int(raw)
    require(result > 0 if positive else result >= 0, key, field + ': invalid sign')
    return result


def exact(value):
    return str(F(value))


def upper(C, L, d, radius):
    C, L = F(C), F(L)
    require(C > 0 and L > 0 and d in (-1, 1) and d * (L - C) >= 0, {}, 'invalid price or limit')
    require(str(radius) in RADII, {}, 'unknown radius')
    limit = d * (L - C)
    return limit if str(radius) == 'LIMIT' else min(limit, F(int(radius), 10000) * C)


def validate_row(values, U):
    U = F(U)
    values = [F(value) for value in values]
    require(U >= 0 and all(0 <= value <= U for value in values), {}, 'row outside limit')
    require(all(a <= b for a, b in zip(values, values[1:])), {}, 'row not monotone')


def evaluate(Q, C, d, K, zero_prefix, tail):
    C, tail = F(C), F(tail)
    require(isinstance(Q, int) and isinstance(K, int) and isinstance(zero_prefix, int)
            and Q >= 0 and K >= 0 and 0 <= zero_prefix <= K and C > 0 and tail >= 0 and d in (-1, 1), {}, 'invalid scenario')
    q = min(Q, K)
    p = max(0, q - zero_prefix) * tail
    g = q * C + d * p
    require(g >= 0, {}, 'negative gross')
    fee = RATE * g
    archive = RATE * Q * C
    price_fee = RATE * d * p
    quantity_fee = -RATE * (Q - q) * C
    require(fee - archive == price_fee + quantity_fee, {}, 'fee decomposition')
    return {'q': q, 'p': p, 'g': g, 'f': fee, 'total': p + fee,
            'fee_delta': fee - archive, 'price_fee': price_fee, 'quantity_fee': quantity_fee,
            'total_delta': p + fee - archive}


def single_bounds(Q, N, C, L, d, radius, mode):
    require(isinstance(Q, int) and isinstance(N, int) and 0 <= Q <= N, {}, 'invalid quantities')
    require(mode in MODES, {}, 'unknown mode')
    U = upper(C, L, d, radius)
    capacities = (N,) if mode == 'FULL_CAP' else (0, Q)
    candidates = sorted({(K, K, F(0)) for K in capacities} | {(K, 0, U) for K in capacities})
    values = [(scenario, evaluate(Q, C, d, *scenario)) for scenario in candidates]
    result = {}
    for metric in METRICS:
        low = min(item[metric] for _, item in values)
        high = max(item[metric] for _, item in values)
        result[metric] = {'low': low, 'high': high,
                          'low_scenario': min(s for s, item in values if item[metric] == low),
                          'high_scenario': min(s for s, item in values if item[metric] == high)}
    return result


def independent_bounds(Wx, NAVx, Sxmin, Sxmax, Wy, NAVy, Symin, Symax):
    Wx, NAVx, Sxmin, Sxmax = map(F, (Wx, NAVx, Sxmin, Sxmax))
    Wy, NAVy, Symin, Symax = map(F, (Wy, NAVy, Symin, Symax))
    require(NAVx > 0 and NAVy > 0 and Sxmin <= Sxmax and Symin <= Symax, {}, 'invalid independent bounds')
    low = 10000 * ((Wx - Sxmax) / NAVx - (Wy - Symin) / NAVy)
    high = 10000 * ((Wx - Sxmin) / NAVx - (Wy - Symax) / NAVy)
    return low, high


def table(raw, name):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        require(tuple(reader.fieldnames or ()) == HEADERS[name], {'file': name}, 'invalid header')
        rows = []
        for line, row in enumerate(reader, 2):
            require(None not in row and all(v is not None for v in row.values()), {'file': name, 'line': line}, 'invalid row')
            rows.append(row)
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Problem('STOP', {'file': name}, 'invalid CSV: ' + type(error).__name__)


def files(root):
    issues, result = [], {}
    try:
        raw = (root / 'kit.csv').read_bytes()
        require(hashlib.sha256(raw).hexdigest() == KIT_SHA, {'file': 'kit.csv'}, 'kit SHA-256 mismatch')
        entries = table(raw, 'kit.csv')
        kit = {row['file']: row['sha256'] for row in entries}
        require(len(entries) == len(kit) == 3 and set(kit) == {'orders.csv', 'positions.csv', 'accounts.csv'},
                {'file': 'kit.csv'}, 'kit composition')
    except FileNotFoundError:
        return {}, [{'status': 'UNKNOWN', 'key': {'file': 'kit.csv'}, 'reason': 'input missing'}]
    except OSError as error:
        return {}, [{'status': 'STOP', 'key': {'file': 'kit.csv'}, 'reason': type(error).__name__}]
    except Problem as error:
        return {}, [error.detail]
    for name in ('orders.csv', 'positions.csv', 'accounts.csv'):
        try:
            raw = (root / name).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == kit[name], {'file': name}, 'SHA-256 mismatch')
            result[name] = table(raw, name)
        except FileNotFoundError:
            issues.append({'status': 'UNKNOWN', 'key': {'file': name}, 'reason': 'input missing'})
        except OSError as error:
            issues.append({'status': 'STOP', 'key': {'file': name}, 'reason': type(error).__name__})
        except Problem as error:
            issues.append(error.detail)
    return result, issues


def base_key(row):
    model, signal, execution = row['model'], row['signal'], row['execution']
    key = {'model': model, 'signal': signal, 'execution': execution}
    require(model in MODELS and signal in DATES and DATES[signal] == execution, key, 'invalid book or date')
    return model, signal, execution


def order_data(rows):
    require(len(rows) == 67, {'file': 'orders.csv'}, 'order count')
    orders, pools, seen = [], {}, set()
    for row in rows:
        model, signal, execution = base_key(row)
        sid, side = row['security_id'], row['side']
        key = {'model': model, 'signal': signal, 'execution': execution, 'security_id': sid, 'side': side}
        require(sid and sid == sid.strip() and side in ('BUY', 'SELL'), key, 'invalid security or side')
        unique = (model, signal, execution, sid)
        require(unique not in seen, key, 'duplicate order')
        seen.add(unique)
        held = integer(row['held'], key, 'held')
        Q = integer(row['qty'], key, 'qty', positive=True)
        C = amount(row['close_usd'], key, 'close_usd', positive=True)
        L = amount(row['limit_usd'], key, 'limit_usd', positive=True)
        d = 1 if side == 'BUY' else -1
        require(d * (L - C) >= 0 and (d == 1 or Q <= held), key, 'limit or sale position')
        control_fee = amount(row['archive_fee_usd'], key, 'archive_fee_usd')
        require(control_fee == RATE * Q * C, key, 'archive fee control')
        group = (execution, sid, side)
        if group in pools:
            require((pools[group]['C'], pools[group]['L']) == (C, L), key, 'inconsistent pool price')
        else:
            pools[group] = {'C': C, 'L': L, 'd': d, 'N': 0, 'models': set()}
        require(model not in pools[group]['models'], key, 'duplicate pool book')
        pools[group]['models'].add(model)
        pools[group]['N'] = max(pools[group]['N'], Q)
        orders.append({'model': model, 'signal': signal, 'execution': execution, 'security_id': sid,
                       'side': side, 'held': held, 'Q': Q, 'C': C, 'L': L, 'd': d, 'group': group})
    require(len(pools) == 32, {'file': 'orders.csv'}, 'pool count')
    require({day: sum(r['signal'] == day for r in orders) for day in DATES} ==
            {'2019-12-31': 30, '2020-01-31': 37}, {'file': 'orders.csv'}, 'date counts')
    return orders, pools


def position_data(rows):
    require(len(rows) == 106, {'file': 'positions.csv'}, 'position count')
    positions = {}
    for row in rows:
        model, signal, execution = base_key(row)
        sid = row['security_id']
        key = {'model': model, 'signal': signal, 'execution': execution, 'security_id': sid}
        require(sid and sid == sid.strip(), key, 'invalid security')
        index = (model, signal, execution, sid)
        require(index not in positions, key, 'duplicate position')
        positions[index] = {'held': integer(row['held'], key, 'held'),
                            'C': amount(row['close_usd'], key, 'close_usd', positive=True),
                            'mark': amount(row['signal_mark_usd'], key, 'signal_mark_usd', positive=True)}
    return positions


def account_data(rows):
    require(len(rows) == 6, {'file': 'accounts.csv'}, 'account count')
    accounts = {}
    expected = {(m, s, DATES[s]) for m in MODELS for s in DATES}
    for row in rows:
        index = base_key(row)
        key = dict(zip(('model', 'signal', 'execution'), index))
        require(index not in accounts, key, 'duplicate account')
        item = {'orders': integer(row['orders'], key, 'orders')}
        for field in HEADERS['accounts.csv'][4:]:
            item[field] = amount(row[field], key, field, positive=(field == 'signal_nav_usd'))
        accounts[index] = item
    require(set(accounts) == expected, {'file': 'accounts.csv'}, 'account composition')
    return accounts


def position_totals(positions):
    totals = {}
    for (model, signal, execution, _), row in positions.items():
        index = (model, signal, execution)
        item = totals.setdefault(index, {'close': F(0), 'signal': F(0)})
        item['close'] += row['held'] * row['C']
        item['signal'] += row['held'] * row['mark']
    return totals


def validate_accounts(orders, positions, accounts):
    totals = position_totals(positions)
    bases, errors = {}, []
    for index, account in accounts.items():
        try:
            own = [r for r in orders if (r['model'], r['signal'], r['execution']) == index]
            key = dict(zip(('model', 'signal', 'execution'), index))
            require(index in totals, key, 'account position composition', 'UNKNOWN')
            for row in own:
                pos_key = (*index, row['security_id'])
                require(pos_key in positions and positions[pos_key]['held'] == row['held'] and positions[pos_key]['C'] == row['C'],
                        {'order': list(pos_key)}, 'order and position mismatch')
            require(len(own) == account['orders'], key, 'account order count')
            archive_fee = sum((RATE * r['Q'] * r['C'] for r in own), F(0))
            reserve = sum((r['Q'] * r['L'] * (1 + RATE) for r in own if r['d'] == 1), F(0))
            buy = sum((r['Q'] * r['C'] * (1 + RATE) for r in own if r['d'] == 1), F(0))
            pending = sum((r['Q'] * r['C'] * (1 - RATE) for r in own if r['d'] == -1), F(0))
            equity = totals[index]['close'] + sum((r['d'] * r['Q'] * r['C'] for r in own), F(0))
            cash = account['signal_cash_usd'] - buy + account['payment_after_trades_usd']
            base = account['signal_cash_usd'] + totals[index]['close'] + account['payment_after_trades_usd'] + account['closing_rights_usd']
            nav = cash + pending + equity + account['closing_rights_usd']
            require(reserve == account['reserved_usd'] and reserve <= account['signal_cash_usd'] and cash >= 0, key, 'reserve or cash')
            require((cash, pending, equity, archive_fee, nav) == tuple(account[name] for name in
                    ('archive_cash_usd', 'archive_pending_usd', 'archive_equity_usd', 'archive_fee_usd', 'archive_nav_usd')),
                    key, 'archive account control')
            require(nav == base - archive_fee, key, 'NAV identity')
            bases[index] = {'position_close': totals[index]['close'], 'base': base, 'nav0': account['signal_nav_usd'],
                            'archive_fee': archive_fee, 'archive_nav': nav}
        except Problem as error:
            errors.append(error.detail)
    return bases, errors


def controls(orders, pools):
    result = []
    for row in orders:
        N = pools[row['group']]['N']
        for radius in RADII:
            U = upper(row['C'], row['L'], row['d'], radius)
            for mode in MODES:
                K = N if mode == 'FULL_CAP' else N // 2
                value = evaluate(row['Q'], row['C'], row['d'], K, K // 2, U)
                result.append({'execution': row['execution'], 'security_id': row['security_id'], 'side': row['side'],
                               'model': row['model'], 'radius': radius, 'mode': mode, 'qty': str(row['Q']), 'capacity': str(K),
                               'filled': str(value['q']), 'walk_usd': exact(value['p']), 'gross_usd': exact(value['g']), 'fee_usd': exact(value['f'])})
    result.sort(key=lambda row: tuple(row[field] for field in CONTROL_FIELDS[:6]))
    require(len(result) == 670 and len({tuple(row[f] for f in CONTROL_FIELDS[:6]) for row in result}) == 670,
            {'file': 'controls.csv'}, 'control composition')
    return result


def scenario_id(signal, model, radius, mode, metric, edge):
    return '|'.join((signal, model, radius, mode, metric, edge))


def costs_and_witnesses(orders, pools, bases):
    result, witnesses, internal = [], [], {}
    for index, base in sorted(bases.items()):
        model, signal, execution = index
        submitted = {r['group']: r for r in orders if (r['model'], r['signal'], r['execution']) == index}
        own = []
        for group, pool in sorted(pools.items()):
            if group[0] == execution:
                own.append(submitted.get(group) or {'model': model, 'signal': signal, 'execution': execution,
                           'security_id': group[1], 'side': group[2], 'Q': 0, 'C': pool['C'], 'L': pool['L'],
                           'd': pool['d'], 'group': group})
        for radius in RADII:
            for mode in MODES:
                row = {'signal': signal, 'execution': execution, 'model': model, 'radius': radius, 'mode': mode,
                       'position_close_usd': exact(base['position_close']), 'base_before_cost_usd': exact(base['base']),
                       'signal_nav_usd': exact(base['nav0']), 'archive_fee_usd': exact(base['archive_fee']),
                       'archive_nav_reconstructed_usd': exact(base['archive_nav'])}
                bounds = [(order, single_bounds(order['Q'], pools[order['group']]['N'], order['C'], order['L'],
                                                order['d'], radius, mode)) for order in own]
                for metric in METRICS:
                    for edge, tag in (('low', 'min'), ('high', 'max')):
                        sid = scenario_id(signal, model, radius, mode, metric, tag)
                        total = sum((values[metric][edge] for _, values in bounds), F(0))
                        row[metric + '_' + tag] = exact(total)
                        row[metric + '_' + tag + '_witness'] = sid
                        witness_sum = F(0)
                        for order, values in bounds:
                            K, cut, tail = values[metric][edge + '_scenario']
                            value = evaluate(order['Q'], order['C'], order['d'], K, cut, tail)
                            require(K <= pools[order['group']]['N'] and tail <= upper(order['C'], order['L'], order['d'], radius),
                                    {'scenario_id': sid, 'security_id': order['security_id']}, 'witness out of bounds')
                            witness_sum += value[metric]
                            witnesses.append({'scenario_id': sid, 'signal': signal, 'execution': execution, 'security_id': order['security_id'],
                                              'side': order['side'], 'model': model, 'radius': radius, 'mode': mode,
                                              'qty': str(order['Q']), 'max_qty': str(pools[order['group']]['N']),
                                              'close_usd': exact(order['C']), 'limit_usd': exact(order['L']),
                                              'bound_deviation_usd': exact(upper(order['C'], order['L'], order['d'], radius)),
                                              'capacity': str(K), 'zero_prefix': str(cut), 'tail_deviation_usd': exact(tail),
                                              'filled': str(value['q']), 'walk_usd': exact(value['p']), 'gross_usd': exact(value['g']),
                                              'fee_usd': exact(value['f']), 'price_fee_delta_usd': exact(value['price_fee']),
                                              'quantity_fee_delta_usd': exact(value['quantity_fee']), 'total_delta_usd': exact(value['total_delta'])})
                        require(witness_sum == total, {'scenario_id': sid}, 'witness sum mismatch')
                result.append(row)
                internal[(signal, model, radius, mode)] = (base, row)
    result.sort(key=lambda r: (r['signal'], r['model'], r['radius'], r['mode']))
    witnesses.sort(key=lambda r: (r['scenario_id'], r['execution'], r['security_id'], r['side']))
    require(len(result) == len(bases) * len(RADII) * len(MODES), {'file': 'costs.csv'}, 'cost row count')
    return result, witnesses, internal


def independent(internal):
    result = []
    for signal, execution in DATES.items():
        for x, y in PAIRS:
            for radius in RADII:
                for mode in MODES:
                    if (signal, x, radius, mode) not in internal or (signal, y, radius, mode) not in internal:
                        continue
                    bx, cx = internal[(signal, x, radius, mode)]
                    by, cy = internal[(signal, y, radius, mode)]
                    low, high = independent_bounds(bx['base'], bx['nav0'], cx['total_min'], cx['total_max'],
                                                   by['base'], by['nav0'], cy['total_min'], cy['total_max'])
                    archive = 10000 * (bx['archive_nav'] / bx['nav0'] - by['archive_nav'] / by['nav0'])
                    require(low <= high, {'signal': signal, 'pair': x + '-' + y}, 'inverted bounds')
                    result.append({'signal': signal, 'execution': execution, 'pair': x + '-' + y, 'radius': radius, 'mode': mode,
                                   'x': x, 'y': y, 'x_position_close_usd': exact(bx['position_close']),
                                   'y_position_close_usd': exact(by['position_close']), 'x_signal_nav_usd': exact(bx['nav0']),
                                   'y_signal_nav_usd': exact(by['nav0']), 'archive_difference_bps': exact(archive),
                                   'lower_bps': exact(low), 'upper_bps': exact(high),
                                   'lower_x_witness': cx['total_max_witness'], 'lower_y_witness': cy['total_min_witness'],
                                   'upper_x_witness': cx['total_min_witness'], 'upper_y_witness': cy['total_max_witness'],
                                   'scope': 'OUTER_INDEPENDENT_BOOKS'})
    expected = sum((signal, x, radius, mode) in internal and (signal, y, radius, mode) in internal
                   for signal in DATES for x, y in PAIRS for radius in RADII for mode in MODES)
    require(len(result) == expected, {'file': 'independent.csv'}, 'independent row count')
    return result


def csv_bytes(fields, records):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode('utf-8')


def calculate(root):
    data, issues = files(root)
    parsed = {}
    for name, parser in (('orders.csv', order_data), ('positions.csv', position_data), ('accounts.csv', account_data)):
        if name in data:
            try:
                parsed[name] = parser(data[name])
            except Problem as error:
                issues.append(error.detail)
    outputs = {}
    if 'orders.csv' in parsed:
        orders, pools = parsed['orders.csv']
        try:
            outputs['controls.csv'] = (CONTROL_FIELDS, controls(orders, pools))
        except Problem as error:
            issues.append(error.detail)
    if 'positions.csv' in parsed:
        totals = position_totals(parsed['positions.csv'])
        rows = [{'model': k[0], 'signal': k[1], 'execution': k[2], 'position_close_usd': exact(v['close']),
                 'position_signal_usd': exact(v['signal'])} for k, v in sorted(totals.items())]
        outputs['position_totals.csv'] = (POSITION_FIELDS, rows)
    if not issues and len(parsed) == 3:
        try:
            bases, account_errors = validate_accounts(orders, parsed['positions.csv'], parsed['accounts.csv'])
            issues.extend(account_errors)
            cost_rows, witness_rows, internal = costs_and_witnesses(orders, pools, bases)
            independent_rows = independent(internal)
            outputs['costs.csv'] = (COST_FIELDS, cost_rows)
            outputs['witnesses.csv'] = (WITNESS_FIELDS, witness_rows)
            outputs['independent.csv'] = (INDEPENDENT_FIELDS, independent_rows)
        except Problem as error:
            issues.append(error.detail)
    status = 'STOP' if any(x['status'] == 'STOP' for x in issues) else 'UNKNOWN' if issues else 'PASS'
    summary = {'status': status, 'scope': 'FIXED_DEVELOPMENT_STATES_NOT_MARKET_DEPTH',
               'input_files_verified': sorted(parsed), 'outputs': {name: len(records) for name, (_, records) in sorted(outputs.items())},
               'independent_bounds': 'OUTER_INDEPENDENT_BOOKS', 'actual_market_depth': 'UNKNOWN',
               'issues': issues, 'first_issue': issues[0] if issues else None}
    return outputs, summary


def publish(output, outputs, summary):
    require(not output.exists() and not output.is_symlink(), {'path': str(output)}, 'output exists')
    staging = Path(tempfile.mkdtemp(prefix='.' + output.name + '.', dir=output.parent))
    try:
        prefix = '' if summary['status'] == 'PASS' else 'partial_'
        for name, (fields, rows) in outputs.items():
            (staging / (prefix + name)).write_bytes(csv_bytes(fields, rows))
        (staging / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        require(not output.exists() and not output.is_symlink(), {'path': str(output)}, 'output exists')
        staging.rename(output)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def main():
    require(len(sys.argv) == 3, {}, 'expected INPUT_DIR NEW_OUTPUT_DIR')
    outputs, summary = calculate(Path(sys.argv[1]))
    publish(Path(sys.argv[2]), outputs, summary)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if summary['status'] == 'PASS' else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Problem as error:
        print(json.dumps(error.detail, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(json.dumps({'status': 'STOP', 'key': {}, 'reason': type(error).__name__ + ': ' + str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
