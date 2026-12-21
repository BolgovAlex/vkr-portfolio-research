#!/usr/bin/env python3
"""Независимая точная сверка четырех таблиц Terra B и исходных счетов"""
from collections import defaultdict
import csv
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

F = Fraction
FEE = F(3, 10000)
MODELS = ('H', 'B', 'M')
DATES = {'2019-12-31': '2020-01-02', '2020-01-31': '2020-02-03'}
PAIRS = (('B', 'H'), ('H', 'M'), ('B', 'M'))
RADII = ('0', '1', '10', '100', 'LIMIT')
MODES = ('FULL_CAP', 'FREE_CAP')
METRICS = ('p', 'f', 'total', 'fee_delta', 'price_fee', 'quantity_fee', 'total_delta')
CONTROL_KEY = ('execution', 'security_id', 'side', 'model', 'radius', 'mode')
CONTROL_FIELDS = (*CONTROL_KEY, 'qty', 'capacity', 'filled', 'walk_usd', 'gross_usd', 'fee_usd')
KIT = '0306f01a57011bef0c5111a5a321121431305c6810d5bae391127f30a6188d2a'
FILES = ('controls.csv', 'position_totals.csv', 'costs.csv', 'independent.csv', 'witnesses.csv', 'summary.json')


def loaded(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream, strict=True))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def value(row, key):
    result = F(row[key])
    assert row[key] == str(result), (key, 'noncanonical rational')
    return result


def invoke(run, inp, out, status):
    process = subprocess.run([sys.executable, '-I', '-B', str(run), str(inp), str(out)],
                             capture_output=True, text=True, timeout=30)
    code = 0 if status == 'PASS' else 2
    assert process.returncode == code and not process.stderr, process.stderr
    result = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    assert result == json.loads(process.stdout) and result['status'] == status, result
    if status != 'PASS':
        assert result['first_issue']['key'] and result['first_issue']['reason']
        assert not any((out / name).exists() for name in FILES if name.endswith('.csv'))
    return result


def cap(c, limit, d, radius):
    slack = d * (limit - c)
    assert slack >= 0
    return slack if radius == 'LIMIT' else min(slack, c * int(radius) / 10000)


def settlement(qty, C, sign, prices):
    fills = prices[:qty]
    q = len(fills)
    G = sum(fills, F(0))
    P = (G - q * C) * sign
    fee = G * FEE
    original = qty * C * FEE
    price = (G - q * C) * FEE
    quantity = (q - qty) * C * FEE
    assert fee - original == price + quantity
    return {'q': q, 'g': G, 'p': P, 'f': fee, 'total': P + fee, 'fee_delta': fee - original,
            'price_fee': price, 'quantity_fee': quantity, 'total_delta': P + fee - original}


def closed(Q, C, sign, U, mode):
    A = FEE * Q * C
    T = Q * U
    J = FEE * sign * T
    free = mode == 'FREE_CAP'
    values = {
        'p': (0, T), 'f': (0 if free else A + min(0, J), A + max(0, J)),
        'total': (0 if free else A, A + (1 + sign * FEE) * T),
        'fee_delta': (-A if free else min(0, J), max(0, J)),
        'price_fee': (min(0, J), max(0, J)), 'quantity_fee': (-A if free else 0, 0),
        'total_delta': (-A if free else 0, (1 + sign * FEE) * T),
    }
    return values


def load_release(source):
    kit_path = source / 'kit.csv'
    assert digest(kit_path) == KIT
    kit = {row['file']: row['sha256'] for row in loaded(kit_path)}
    assert set(kit) == {'accounts.csv', 'orders.csv', 'positions.csv'}
    for name, pin in kit.items():
        assert digest(source / name) == pin, name
    accounts, orders, positions = (loaded(source / name) for name in ('accounts.csv', 'orders.csv', 'positions.csv'))
    assert (len(orders), len(positions), len(accounts)) == (67, 106, 6)
    states = {(r['model'], r['signal']): r for r in accounts}
    groups, pos, counts = {}, {}, defaultdict(int)
    for row in positions:
        m, s, e, sid = (row[k] for k in ('model', 'signal', 'execution', 'security_id'))
        assert e == DATES[s] and m in MODELS and (m, s, sid) not in pos
        pos[m, s, sid] = row
    for row in orders:
        m, s, e, sid, side = (row[k] for k in ('model', 'signal', 'execution', 'security_id', 'side'))
        d = {'BUY': 1, 'SELL': -1}[side]
        C, L, Q = F(row['close_usd']), F(row['limit_usd']), int(row['qty'])
        assert e == DATES[s] and C > 0 and L > 0 and Q > 0 and cap(C, L, d, 'LIMIT') >= 0
        position = pos[m, s, sid]
        assert F(position['close_usd']) == C and int(position['held']) == int(row['held'])
        assert d == 1 or Q <= int(position['held'])
        assert F(row['archive_fee_usd']) == Q * C * FEE
        group = groups.setdefault((e, sid, side), {'C': C, 'L': L, 'd': d, 'Q': {}, 's': s})
        assert (group['C'], group['L'], group['s']) == (C, L, s) and m not in group['Q']
        group['Q'][m] = Q
        counts[s] += 1
    assert len(groups) == 32 and dict(counts) == {'2019-12-31': 30, '2020-01-31': 37}
    for group in groups.values():
        group['N'] = max(group['Q'].values())
    balances = {}
    for (m, s), row in states.items():
        assert row['execution'] == DATES[s]
        start = F(row['signal_cash_usd'])
        pay = F(row['payment_after_trades_usd'])
        rights = F(row['closing_rights_usd'])
        held_at_close = {sid: int(v['held']) for (model, signal, sid), v in pos.items() if (model, signal) == (m, s)}
        C_at_close = {sid: F(pos[m, s, sid]['close_usd']) for sid in held_at_close}
        equity0 = sum(held * C_at_close[sid] for sid, held in held_at_close.items())
        equity_signal = sum(held * F(pos[m, s, sid]['signal_mark_usd']) for sid, held in held_at_close.items())
        payment, commission, reserve, pending, norders = F(0), F(0), F(0), F(0), 0
        for (_, sid, _), group in groups.items():
            if group['s'] != s or m not in group['Q']:
                continue
            q, price, d = group['Q'][m], group['C'], group['d']
            norders += 1
            gross = q * price
            fee = FEE * gross
            commission += fee
            held_at_close[sid] += d * q
            assert held_at_close[sid] >= 0
            if d == 1:
                payment += gross + fee
                reserve += q * group['L'] * (1 + FEE)
            else:
                pending += gross - fee
        cash = start - payment + pay
        equity = sum(held_at_close[sid] * C_at_close[sid] for sid in held_at_close)
        nav = cash + pending + equity + rights
        base = start + pay + rights + equity0
        assert base - commission == nav and payment <= reserve <= start
        assert norders == int(row['orders']) and reserve == F(row['reserved_usd'])
        for computed, field in zip((cash, pending, equity, commission, nav), ('cash', 'pending', 'equity', 'fee', 'nav')):
            assert computed == F(row['archive_' + field + '_usd']), (m, s, field)
        balances[m, s] = {'equity0': equity0, 'equity_signal': equity_signal, 'base': base, 'fee': commission,
                          'nav': nav, 'nav0': F(row['signal_nav_usd'])}
    assert set(balances) == set(product(MODELS, DATES))
    return groups, balances


def controls_check(out, groups):
    ordered_keys = []
    expected = {}
    for (execution, security, side), group in groups.items():
        c, limit, d, N = (group[k] for k in ('C', 'L', 'd', 'N'))
        for (m, Q), radius, mode in product(group['Q'].items(), RADII, MODES):
            K = N if mode == 'FULL_CAP' else N // 2
            limit_deviation = cap(c, limit, d, radius)
            prices = [c] * (K // 2) + [c + d * limit_deviation] * (K - K // 2)
            v = settlement(Q, c, d, prices)
            values = (Q, K, v['q'], v['p'], v['g'], v['f'])
            expected[execution, security, side, m, radius, mode] = tuple(map(str, values))
    rows = loaded(out / 'controls.csv')
    assert tuple(rows[0]) == CONTROL_FIELDS and b'\r' not in (out / 'controls.csv').read_bytes()
    for row in rows:
        k = tuple(row[i] for i in CONTROL_KEY)
        ordered_keys.append(k)
        assert tuple(row[i] for i in CONTROL_FIELDS[6:]) == expected[k], k
    assert len(ordered_keys) == len(expected) == 670
    assert ordered_keys == sorted(expected)
    return len(expected)


def bounds_check(out, groups, balances):
    close_controls = loaded(out / 'position_totals.csv')
    assert {(r['model'], r['signal']) for r in close_controls} == set(balances) and len(close_controls) == 6
    for row in close_controls:
        base = balances[row['model'], row['signal']]
        assert DATES[row['signal']] == row['execution']
        assert value(row, 'position_close_usd') == base['equity0']
        assert value(row, 'position_signal_usd') == base['equity_signal']
    observed = {}
    for row in loaded(out / 'costs.csv'):
        s, m, radius, mode = (row[k] for k in ('signal', 'model', 'radius', 'mode'))
        k = (s, m, radius, mode)
        assert k not in observed and row['execution'] == DATES[s]
        base = balances[m, s]
        for field, internal in (('position_close_usd', 'equity0'), ('base_before_cost_usd', 'base'),
                                ('archive_fee_usd', 'fee'), ('archive_nav_reconstructed_usd', 'nav'), ('signal_nav_usd', 'nav0')):
            assert value(row, field) == base[internal], (k, field)
        expected = defaultdict(lambda: [F(0), F(0)])
        for group in groups.values():
            if s != group['s']:
                continue
            c, limit, d = (group[x] for x in ('C', 'L', 'd'))
            Q = group['Q'].get(m, 0)
            for metric, (lo, hi) in closed(Q, c, d, cap(c, limit, d, radius), mode).items():
                expected[metric][0] += lo
                expected[metric][1] += hi
        for metric, (lo, hi) in expected.items():
            assert (value(row, metric + '_min'), value(row, metric + '_max')) == (lo, hi), (k, metric)
        if radius == '0' and mode == 'FULL_CAP':
            assert value(row, 'total_min') == value(row, 'total_max') == base['fee']
            assert value(row, 'p_min') == value(row, 'p_max') == 0
        if mode == 'FREE_CAP':
            assert value(row, 'p_min') == value(row, 'f_min') == value(row, 'total_min') == 0
            assert value(row, 'fee_delta_min') == -base['fee']
        observed[k] = row
    assert set(observed) == set(product(DATES, MODELS, RADII, MODES)) and len(observed) == 60
    return observed


def witnesses_check(out, groups, costs):
    witness_refs = {}
    for (s, m, r, mode), cost in costs.items():
        for metric, edge in product(METRICS, ('min', 'max')):
            ref = cost[metric + '_' + edge + '_witness']
            assert ref == '|'.join((s, m, r, mode, metric, edge)) and ref not in witness_refs
            witness_refs[ref] = (s, m, r, mode, metric, edge, value(cost, metric + '_' + edge))
    sums = defaultdict(F)
    composition = defaultdict(set)
    zero_capacity_rows = zero_qty_rows = 0
    zero_packages = defaultdict(lambda: {'keys': 0, 'p': F(0), 'f': F(0), 'fee_delta': F(0)})
    rows = loaded(out / 'witnesses.csv')
    for row in rows:
        ref = row['scenario_id']
        s, m, r, mode, metric, edge, _ = witness_refs[ref]
        assert (s, m, r, mode) == (row['signal'], row['model'], row['radius'], row['mode'])
        key = row['execution'], row['security_id'], row['side']
        group = groups[key]
        assert group['s'] == s and key not in composition[ref]
        composition[ref].add(key)
        c, limit, d, N = (group[k] for k in ('C', 'L', 'd', 'N'))
        Q = group['Q'].get(m, 0)
        U = cap(c, limit, d, r)
        assert (int(row['qty']), int(row['max_qty'])) == (Q, N)
        assert (value(row, 'close_usd'), value(row, 'limit_usd'), value(row, 'bound_deviation_usd')) == (c, limit, U)
        K, cut, tail = int(row['capacity']), int(row['zero_prefix']), value(row, 'tail_deviation_usd')
        assert 0 <= cut <= K <= N and 0 <= tail <= U and (mode != 'FULL_CAP' or K == N)
        prices = [c] * cut + [c + d * tail] * (K - cut)
        assert all(price > 0 and d * (price - limit) <= 0 for price in prices)
        assert all(d * (after - before) >= 0 for before, after in zip(prices, prices[1:]))
        vals = settlement(Q, c, d, prices)
        for name, value_key in (('filled', 'q'), ('walk_usd', 'p'), ('gross_usd', 'g'), ('fee_usd', 'f'),
                                ('price_fee_delta_usd', 'price_fee'), ('quantity_fee_delta_usd', 'quantity_fee'),
                                ('total_delta_usd', 'total_delta')):
            assert value(row, name) == vals[value_key], (ref, key, name)
        expected = closed(Q, c, d, U, mode)[metric][edge == 'max']
        assert vals[metric] == expected, (ref, key)
        capacities = (N,) if mode == 'FULL_CAP' else (0, Q)
        canonical = {(k, n, u) for k in capacities for n, u in ((0, U), (k, F(0)))}
        attaining = [item for item in canonical if settlement(Q, c, d, [c] * item[1] +
                    [c + d * item[2]] * (item[0] - item[1]))[metric] == expected]
        assert (K, cut, tail) == min(attaining), (ref, key, 'tie')
        sums[ref] += vals[metric]
        if K == 0:
            assert (vals['p'], vals['f'], vals['fee_delta']) == (0, 0, -Q * c * FEE)
            zero_capacity_rows += 1
        if mode == 'FREE_CAP' and edge == 'min' and metric in ('total', 'fee_delta'):
            assert K == 0
            package = zero_packages[ref]
            package['keys'] += 1
            for field in ('p', 'f', 'fee_delta'):
                package[field] += vals[field]
        if Q == 0:
            assert all(v == 0 for v in vals.values())
            zero_qty_rows += 1
    assert len(rows) == 13440 and len(sums) == len(witness_refs) == 840
    for ref, (s, _, _, _, _, _, v) in witness_refs.items():
        assert sums[ref] == v
        assert composition[ref] == {key for key, group in groups.items() if group['s'] == s}
    assert len(zero_packages) == 60
    packages = {}
    for (s, m, radius, mode), cost in costs.items():
        if mode != 'FREE_CAP':
            continue
        label = f'{s}|{m}|{radius}'
        archive = value(cost, 'archive_fee_usd')
        for metric in ('total', 'fee_delta'):
            record = zero_packages[cost[metric + '_min_witness']]
            keys = len({key for key, group in groups.items() if group['s'] == s})
            assert record == {'keys': keys, 'p': 0, 'f': 0, 'fee_delta': -archive}, label
        packages[label] = {'keys': keys, 'capacity_on_every_key': 0, 'walk_usd': '0', 'fee_usd': '0',
                           'fee_delta_usd': str(-archive), 'archive_fee_usd': str(archive)}
    assert len(packages) == 30
    return sums, {'rows': len(rows), 'scenarios': len(sums), 'zero_capacity_rows': zero_capacity_rows,
                  'zero_quantity_rows': zero_qty_rows}, {
                      'status': 'PASS', 'accounts': 6, 'packages': len(packages),
                      'witnesses': len(zero_packages), 'checks': packages}


def independent_check(out, balances, costs, sums):
    rows = loaded(out / 'independent.csv')
    found = []
    for row in rows:
        s, pair, radius, mode = (row[k] for k in ('signal', 'pair', 'radius', 'mode'))
        x, y = pair.split('-')
        assert (x, y) in PAIRS and (row['x'], row['y']) == (x, y)
        assert row['execution'] == DATES[s] and row['scope'] == 'OUTER_INDEPENDENT_BOOKS'
        found.append((s, pair, radius, mode))
        bx, by = balances[x, s], balances[y, s]
        cx, cy = costs[s, x, radius, mode], costs[s, y, radius, mode]
        for label, base in (('x', bx), ('y', by)):
            assert value(row, label + '_signal_nav_usd') == base['nav0']
            assert value(row, label + '_position_close_usd') == base['equity0']
        D = lambda X, Y: 10000 * (X / bx['nav0'] - Y / by['nav0'])
        assert value(row, 'archive_difference_bps') == D(bx['nav'], by['nav'])
        for bound, x_extreme, y_extreme in (('lower', 'max', 'min'), ('upper', 'min', 'max')):
            sx, sy = row[f'{bound}_x_witness'], row[f'{bound}_y_witness']
            assert sx == cx[f'total_{x_extreme}_witness'] and sy == cy[f'total_{y_extreme}_witness']
            assert value(row, bound + '_bps') == D(bx['base'] - sums[sx], by['base'] - sums[sy])
    expected = [(s, '-'.join(p), r, mode) for s, p, r, mode in product(DATES, PAIRS, RADII, MODES)]
    assert len(found) == len(expected) == 60 and set(found) == set(expected)
    assert list(dict.fromkeys((s, pair) for s, pair, _, _ in found)) == list(dict.fromkeys((s, pair) for s, pair, _, _ in expected))
    return len(rows)


def negative_check(run, inp, out, work):
    report = {}
    mutations = {
        'tampered_orders': ('orders.csv', lambda p: p.write_bytes(p.read_bytes().replace(b',BUY,', b',SELL,', 1)), 'STOP',
                            ('position_totals.csv',)),
        'missing_orders': ('orders.csv', Path.unlink, 'UNKNOWN', ('position_totals.csv',)),
        'missing_positions': ('positions.csv', Path.unlink, 'UNKNOWN', ('controls.csv',)),
        'missing_accounts': ('accounts.csv', Path.unlink, 'UNKNOWN', ('controls.csv', 'position_totals.csv')),
        'missing_kit': ('kit.csv', Path.unlink, 'UNKNOWN', ()),
    }
    for name, (file, edit, status, unchanged) in mutations.items():
        alternate = work / (name + '_input')
        shutil.copytree(inp, alternate)
        edit(alternate / file)
        result = work / (name + '_output')
        summary = invoke(run, alternate, result, status)
        assert summary['first_issue']['key']['file'] == file
        for table in unchanged:
            assert (out / table).read_bytes() == (result / ('partial_' + table)).read_bytes(), (name, table)
        report[name] = {'status': status, 'unchanged_partial_tables': list(unchanged)}
    return report


def downstream_account_failure(module, inp, out):
    inputs, initial_issues = module['files'](inp)
    assert not initial_issues
    row = next(r for r in inputs['accounts.csv'] if (r['model'], r['signal']) == ('B', '2020-01-31'))
    row['archive_nav_usd'] = '0'
    with patch.dict(module['calculate'].__globals__, files=lambda _: (inputs, [])):
        output, summary = module['calculate'](inp)
    assert summary['status'] == 'STOP' and any(issue['key'] == {
        'model': 'B', 'signal': '2020-01-31', 'execution': '2020-02-03'} for issue in summary['issues'])
    assert summary['outputs'] == {'controls.csv': 670, 'costs.csv': 50, 'independent.csv': 40,
                                  'position_totals.csv': 6, 'witnesses.csv': 10920}, summary
    for name in ('controls.csv', 'costs.csv', 'independent.csv', 'position_totals.csv', 'witnesses.csv'):
        _, rows = output[name]
        if name in ('costs.csv', 'witnesses.csv'):
            retained = lambda r: (r['model'], r['signal']) != ('B', '2020-01-31')
        elif name == 'independent.csv':
            retained = lambda r: not (r['signal'] == '2020-01-31' and 'B' in (r['x'], r['y']))
        else:
            retained = lambda r: True
        assert rows == [r for r in loaded(out / name) if retained(r)], name
    return {'status': 'STOP', 'reason': 'B 2020-01-31 archive NAV changed after the hash gate',
            'retained_costs': 50, 'retained_independent': 40}


def artificial(module):
    evaluate, validate, problem = (module[k] for k in ('evaluate', 'validate_row', 'Problem'))
    for d, gross, fee in ((1, F('200.1'), F('0.06003')), (-1, F('199.9'), F('0.05997'))):
        value = evaluate(3, F(100), d, 2, 1, F('0.1'))
        assert (value['q'], value['p'], value['g'], value['f']) == (2, F('0.1'), gross, fee)
        assert value['price_fee'] == d * F('0.00003') and value['quantity_fee'] == F('-.03')
        small = evaluate(1, F(100), d, 2, 1, F('0.1'))
        assert small['g'] == 100 and small['p'] == 0
        zero = evaluate(3, F(100), d, 0, 0, F(0))
        assert zero['f'] == zero['p'] == zero['total'] == 0 and zero['fee_delta'] == F('-.09')
        L = 100 + d
        for mode, radius, Q, N in product(MODES, ('0', '10', 'LIMIT'), range(3), range(3)):
            if Q > N:
                continue
            U = cap(F(100), F(L), d, radius)
            observed = module['single_bounds'](Q, N, 100, L, d, radius, mode)
            for k, (lo, hi) in closed(Q, F(100), d, U, mode).items():
                assert (observed[k]['low'], observed[k]['high']) == (lo, hi)
    for values, ceiling in (([0, 2, 1], 2), ([0, 3], 2), ([-1, 0], 2)):
        try:
            validate(values, ceiling)
        except problem:
            continue
        raise AssertionError('row accepted')
    return {'buy_sell': 'PASS', 'same_prefix': 'PASS', 'zero_capacity': 'PASS',
            'nonmonotone_or_out_of_range': 'REJECTED', 'different_denominators': 'PASS' if
            module['independent_bounds'](1100, 1000, 0, 2, 2000, 2000, 0, 4) == (980, 1020) else 'FAIL'}


def publication_check(module, work):
    problem = module['Problem']
    result = {}
    publish = module['publish']
    for name in (*FILES, 'rename'):
        output = work / ('error_' + name)
        write = Path.write_bytes
        write_text = Path.write_text

        def fail_bytes(path, data):
            if path.name == name:
                write(path, data[:1])
                raise OSError('injected write failure')
            return write(path, data)

        def fail_text(path, data, **kwargs):
            if path.name == name:
                write_text(path, data[:1], **kwargs)
                raise OSError('injected write failure')
            return write_text(path, data, **kwargs)

        try:
            if name == 'rename':
                with patch.object(Path, 'rename', side_effect=OSError('injected rename failure')):
                    publish(output, {'controls.csv': (('a',), [{'a': 1}])}, {'status': 'PASS'})
            else:
                with patch.object(Path, 'write_bytes', fail_bytes), patch.object(Path, 'write_text', fail_text):
                    tables = {file: (('a',), [{'a': 1}]) for file in FILES if file.endswith('.csv')}
                    publish(output, tables, {'status': 'PASS'})
        except (OSError, problem):
            assert not output.exists() and not list(work.glob('.' + output.name + '.*')), name
        else:
            raise AssertionError('injection did not fire: ' + name)
        result[name] = 'REJECTED_NO_OUTPUT_OR_STAGING'
    output = work / 'preexisting'
    output.mkdir()
    sentinel = output / 'sentinel'
    sentinel.write_text('check', encoding='utf-8')
    try:
        publish(output, {}, {'status': 'PASS'})
    except problem:
        assert sentinel.read_text(encoding='utf-8') == 'check'
    else:
        raise AssertionError('existing output accepted')
    result['preexisting_output'] = 'REJECTED_EXISTING_UNCHANGED'
    return result


def main():
    inp = Path(sys.argv[1]).resolve()
    run = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else Path(__file__).with_name('run.py').resolve()
    groups, balances = load_release(inp)
    module = runpy.run_path(str(run))
    with TemporaryDirectory(prefix='r24-review-run-') as name:
        work = Path(name)
        out = work / 'full'
        summary = invoke(run, inp, out, 'PASS')
        assert summary['actual_market_depth'] == 'UNKNOWN' and not summary['issues']
        controls = controls_check(out, groups)
        costs = bounds_check(out, groups, balances)
        sums, witnesses, zero_packages = witnesses_check(out, groups, costs)
        pairs = independent_check(out, balances, costs, sums)
        artificial_checks = artificial(module)
        assert 'FAIL' not in artificial_checks.values()
        report = {'status': 'PASS', 'run_sha256': digest(run), 'scope': 'CONDITIONAL_DEVELOPMENT_BOUNDS',
                  'archive_checks': {'independent_account_controls': len(balances), 'controls': controls, 'costs': len(costs),
                                     'independent': pairs, 'witnesses': witnesses},
                  'input_failures': negative_check(run, inp, out, work),
                  'artificial': artificial_checks, 'zero_capacity_packages': zero_packages,
                  'publication_failures': publication_check(module, work),
                  'output_sha256': {name: digest(out / name) for name in FILES}}
        report['downstream_account_failure'] = downstream_account_failure(module, inp, out)
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
