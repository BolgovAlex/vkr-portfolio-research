#!/usr/bin/env python3
"""Независимый расчет прав из входных данных и проверка публичного интерфейса"""
import csv
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
import runpy
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
R22 = HERE.parents[1]
RUN = HERE / 'run.py'
BOOKS = ('H', 'B', 'M')
START, SIGNAL, END = '2019-12-31', '2020-01-31', '2020-02-03'
FIRST, MID, WEEKEND = '2020-01-02', '2020-01-03', '2020-01-04'
FIRST_MARKET = 'market/' + START + '/events.csv'
NEXT_MARKET = 'market/' + SIGNAL + '/events.csv'
PACKAGE = ('model', 'signal', 'execution')
TRADE = (*PACKAGE, 'security_id')
EVENT_KEY = ('model', 'date', 'security_id', 'type', 'origin')
OPEN_KEY = ('model', 'security_id', 'origin', 'scheduled_date')
MARKET_FIELDS = ('date', 'security_id', 'per_share_usd', 'scheduled_date')
HEADERS = {
    'calendar.csv': ('date',), 'packets.csv': (*PACKAGE, 'order_count', 'orders_sha256'),
    'orders.csv': (*TRADE, 'held_at_signal', 'signed_order', 'signal_mark_usd', 'order_limit_usd'),
    'fills.csv': (*TRADE, 'archived_fill', 'fill_price_usd'),
    FIRST_MARKET: MARKET_FIELDS, NEXT_MARKET: MARKET_FIELDS,
}


def read(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream, strict=True))


def write(path, fields, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def key(row, fields):
    return tuple(row[name] for name in fields)


def indexed(path, keys, values):
    observed = {}
    for row in read(path):
        item = key(row, keys)
        assert item not in observed, item
        observed[item] = tuple(Fraction(row[name]) for name in values)
    return observed


def invoke(inp, out, expected='PASS'):
    proc = subprocess.run([sys.executable, '-I', '-B', str(RUN), str(inp), str(out)],
                          capture_output=True, text=True, timeout=30, cwd=out.parent)
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    complete = expected == 'PASS'
    assert summary['status'] == expected and proc.returncode == (0 if complete else 2), proc.stderr
    for name in ('events.csv', 'open_rights.csv'):
        assert (out / name).exists() == complete, name
    if not complete:
        assert summary['first_issue']['key'] and summary['first_issue']['reason']
    prefix = '' if complete else 'partial_'
    return (summary, indexed(out / (prefix + 'events.csv'), EVENT_KEY, ('amount_usd',)),
            indexed(out / (prefix + 'open_rights.csv'), OPEN_KEY, ('held_shares', 'per_share_usd', 'amount_usd')))


def derive(fills, market, cutoff):
    events, opened = {}, {}
    for entry in market:
        ex, security, rate, pay = key(entry, MARKET_FIELDS)
        rate = Fraction(rate)
        for model in BOOKS:
            held = sum(int(row['archived_fill']) for row in fills if row['model'] == model
                       and row['security_id'] == security and row['execution'] < ex)
            amount = held * rate
            events[model, ex, security, 'dividend_entitlement', ex] = (amount,)
            if pay <= cutoff:
                events[model, pay, security, 'dividend_payment', ex] = (amount,)
            else:
                opened[model, security, ex, pay] = (held, rate, amount)
    return events, opened


def archive(root):
    kits = [r for r in read(R22 / 'kit.csv') if r['role'] == 'terra_b']
    checked, event_sets = {}, {}
    for scope in ('prefix', 'full'):
        dest = root / ('archive-' + scope)
        prep = subprocess.run([sys.executable, '-I', '-B', str(R22 / 'prepare.py'), 'terra_b', str(dest)],
                              capture_output=True, text=True, timeout=30)
        assert prep.returncode == 0, prep.stderr
        assert {p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file()} == {r['file'] for r in kits}
        for row in kits:
            assert sha256((dest / row['file']).read_bytes()).hexdigest() == row['sha256']
        inp = dest / scope
        shutil.rmtree(dest / ('full' if scope == 'prefix' else 'prefix'))
        assert (inp / NEXT_MARKET).exists() == (scope == 'full')
        sessions = [r['date'] for r in read(inp / 'calendar.csv')]
        cutoff = sessions[-1]
        expected = {(m, s, sessions[sessions.index(s) + 1]) for m in BOOKS for s in (START, SIGNAL) if s < cutoff}
        registry = read(inp / 'packets.csv')
        assert {key(r, PACKAGE) for r in registry} == expected and len(registry) == len(expected)
        fills = read(inp / 'fills.csv')
        orders = read(inp / 'orders.csv')
        submissions = {key(r, TRADE): r for r in orders}
        assert set(submissions) == {key(r, TRADE) for r in fills} and len(submissions) == len(orders) == len(fills)
        for packet in registry:
            group = key(packet, PACKAGE)
            rows = [key(submissions[k], HEADERS['orders.csv']) for k in sorted(submissions) if k[:3] == group]
            canonical = json.dumps([group, rows], ensure_ascii=True, separators=(',', ':')).encode('ascii')
            assert (int(packet['order_count']), packet['orders_sha256']) == (len(rows), sha256(canonical).hexdigest())
        for fill in fills:
            order = submissions[key(fill, TRADE)]
            held = sum(int(r['archived_fill']) for r in fills if r['model'] == order['model']
                       and r['security_id'] == order['security_id'] and r['execution'] <= order['signal'])
            qty, limit = int(fill['archived_fill']), Fraction(order['order_limit_usd'])
            assert held == int(order['held_at_signal']) and held >= 0
            assert qty in (0, int(order['signed_order']))
            if qty:
                price = Fraction(fill['fill_price_usd'])
                assert price > 0 and (price <= limit if qty > 0 else price >= limit and -qty <= held)
            else:
                assert fill['fill_price_usd'] == ''
        market = read(inp / FIRST_MARKET) + (read(inp / NEXT_MARKET) if scope == 'full' else [])
        expected_events, expected_open = derive(fills, market, cutoff)
        out = root / ('out-' + scope)
        _, events, opened = invoke(inp, out)
        assert events == expected_events and opened == expected_open, scope
        event_sets[scope] = events
        checked[scope] = {'packets': len(registry), 'fills': len(fills), 'events': len(events),
                          'zeros': sum(value[0] == 0 for value in events.values()), 'open_rights': len(opened),
                          'open_by_book_usd': {m: str(sum(r[2] for k, r in opened.items() if k[0] == m)) for m in BOOKS},
                          'events_sha256': sha256((out / 'events.csv').read_bytes()).hexdigest()}
    assert event_sets['prefix'] == {k: v for k, v in event_sets['full'].items() if k[1] <= SIGNAL}
    return checked


def synthetic(root):
    spec = importlib.util.spec_from_file_location('r22_independent_packets', R22 / 'packets.py')
    packets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packets)
    orders = [dict(zip(HEADERS['orders.csv'], vals)) for vals in (
        ('H', START, FIRST, 'TEST.A', '0', '3', '10', '10.5'),
        ('H', START, FIRST, 'TEST.B', '0', '2', '10', '10.5'),
        ('B', START, FIRST, 'TEST.C', '0', '1', '10', '10.5'),
        ('H', SIGNAL, END, 'TEST.A', '3', '-1', '10', '9.5'),
    )]
    fills = [dict(zip(HEADERS['fills.csv'], (*key(r, TRADE), r['signed_order'], '10'))) for r in orders]
    fills[2].update(archived_fill='0', fill_price_usd='')
    groups = [dict(zip(PACKAGE, (m, s, e))) for s, e in ((START, FIRST), (SIGNAL, END)) for m in BOOKS]
    registry = packets.seal(groups, orders)
    registry_hash = sha256(json.dumps(registry, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    early = [dict(zip(MARKET_FIELDS, vals)) for vals in (
        (FIRST, 'TEST.A', '1/4', WEEKEND), (MID, 'TEST.A', '1/4', WEEKEND),
        (MID, 'TEST.B', '1/3', WEEKEND), (MID, 'TEST.C', '1/5', WEEKEND), (MID, 'TEST.ZERO', '0', WEEKEND),
    )]
    late = [dict(zip(MARKET_FIELDS, (END, 'TEST.A', '1/10', '2020-02-05')))]
    calendar = [{'date': d} for d in (START, FIRST, MID, SIGNAL, END)]
    data = {'calendar.csv': calendar, 'packets.csv': registry, 'orders.csv': orders, 'fills.csv': fills,
            FIRST_MARKET: early, NEXT_MARKET: late}
    suite = {}

    def case(name, status='PASS', changes=None):
        inp = root / name
        for file, records in dict(data, **(changes or {})).items():
            if records is not None:
                write(inp / file, HEADERS[file], records)
        summary, events, opened = invoke(inp, root / (name + '-out'), status)
        suite[name] = {'status': summary['status'], 'events': len(events), 'open_rights': len(opened)}
        return events, opened

    full, full_open = case('full')
    assert (full, full_open) == derive(fills, early + late, END) and len(full) == 33 and len(full_open) == 3
    assert full['H', WEEKEND, 'TEST.B', 'dividend_payment', MID] == (Fraction(2, 3),)
    assert full['H', END, 'TEST.A', 'dividend_entitlement', END] == (Fraction(3, 10),)
    assert full['B', WEEKEND, 'TEST.C', 'dividend_payment', MID] == (0,)
    past, past_open = case('prefix', changes={'calendar.csv': calendar[:-1], 'orders.csv': orders[:-1],
                                             'fills.csv': fills[:-1], NEXT_MARKET: None,
                                             'packets.csv': [r for r in registry if r['signal'] == START]})
    assert past == {k: v for k, v in full.items() if k[1] <= SIGNAL} and len(past) == 30 and not past_open
    assert case('late_duplicate', 'STOP', {'fills.csv': fills + [dict(fills[-1])]}) == (full, full_open)
    extra = dict(fills[-1], execution='2020-02-02', security_id='TEST.EXTRA')
    assert case('extra_invalid_day', 'STOP', {'fills.csv': fills + [extra]}) == (full, full_open)
    known = {k: v for k, v in full.items() if not (k[0] == 'H' and k[2] == 'TEST.A' and k[4] > FIRST)}
    known_open = {k: v for k, v in full_open.items() if k[0] != 'H'}
    assert len(known) == 30
    assert case('one_missing_fill', 'UNKNOWN', {'fills.csv': fills[1:]}) == (known, known_open)
    no_groups = {'orders.csv': orders[:1], 'fills.csv': fills[:1], 'packets.csv': packets.seal(groups, orders[:1])}
    assert case('empty_BM_groups', changes=no_groups) == derive(fills[:1], early + late, END)
    lost_book = {f: [r for r in data[f] if r['model'] != 'B'] for f in ('packets.csv', 'orders.csv', 'fills.csv')}
    assert case('missing_B_package', 'UNKNOWN', lost_book) == (
        {k: v for k, v in full.items() if not (k[0] == 'B' and k[4] > FIRST)},
        {k: v for k, v in full_open.items() if k[0] != 'B'})
    assert case('correlated_delete', 'STOP', {'orders.csv': orders[1:], 'fills.csv': fills[1:]}) == (
        {k: v for k, v in full.items() if not (k[0] == 'H' and k[4] > FIRST)}, known_open)
    assert case('reorder', changes={'packets.csv': registry[::-1], 'orders.csv': orders[::-1],
                                    'fills.csv': fills[::-1]}) == (full, full_open)
    assert case('changed_fill_qty', 'STOP', {'fills.csv': [dict(fills[0], archived_fill='2'), *fills[1:]]}) == (known, known_open)
    assert case('late_missing_schedule', 'UNKNOWN', {NEXT_MARKET: [dict(late[0], scheduled_date='')]}) == (full, {})
    assert case('first_missing_rate', 'UNKNOWN', {FIRST_MARKET: [dict(early[0], per_share_usd=''), *early[1:]]}) == (
        {k: v for k, v in full.items() if k[4] != FIRST}, full_open)
    assert case('missing_second', 'UNKNOWN', {NEXT_MARKET: None}) == ({k: v for k, v in full.items() if k[4] != END}, {})
    nonempty_price = {'fills.csv': [*fills[:2], dict(fills[2], fill_price_usd='UNKNOWN'), fills[-1]]}
    assert case('refusal_nonempty_price', 'STOP', nonempty_price) == (
        {k: v for k, v in full.items() if not (k[0] == 'B' and k[2] == 'TEST.C' and k[4] > FIRST)}, full_open)
    empty_registry = packets.seal(groups, [])
    empty_events, empty_open = derive([], early + late, END)
    empty = {'packets.csv': empty_registry, 'orders.csv': [], 'fills.csv': []}
    for filename in ('fills.csv', 'orders.csv'):
        changes = dict(empty, **{filename: None})
        assert case('missing_' + filename.removesuffix('.csv') + '_empty', 'UNKNOWN', changes) == (
            empty_events, empty_open)
    unsettled = {('H', 'TEST.A'), ('H', 'TEST.B'), ('B', 'TEST.C')}
    assert case('missing_fills_mixed', 'UNKNOWN', {'fills.csv': None}) == (
        {k: v for k, v in full.items() if not ((k[0], k[2]) in unsettled and k[4] > FIRST)},
        {k: v for k, v in full_open.items() if (k[0], k[1]) not in unsettled})
    assert case('missing_orders_mixed', 'UNKNOWN', {'orders.csv': None}) == (
        {k: v for k, v in full.items() if k[0] == 'M' or k[4] == FIRST},
        {k: v for k, v in full_open.items() if k[0] == 'M'})
    assert len(suite) == 18
    return {'registry_sha256': registry_hash, 'case_count': len(suite), 'checks': suite}


def output_failures(root):
    runtime = runpy.run_path(str(RUN))
    save, rename = Path.write_bytes, Path.rename
    checks = {}
    for name in ('rights_diagnostics.csv', 'open_rights.csv', 'summary.json', 'events.csv', 'publish_directory'):
        out = root / ('io-' + name)

        def fail_write(path, payload):
            if path.name == name:
                save(path, payload[:max(1, len(payload) // 2)])
                raise OSError('injected partial write')
            return save(path, payload)

        def fail_rename(path, target):
            if name == 'publish_directory' and target == out:
                raise OSError('injected directory publication failure')
            return rename(path, target)

        with patch.object(Path, 'write_bytes', fail_write), patch.object(Path, 'rename', fail_rename):
            try:
                runtime['write_outputs'](out, [], [], [], {'status': 'PASS'})
            except runtime['Problem'] as error:
                assert error.detail['status'] == 'STOP' and error.detail['field'] == 'output'
            else:
                raise AssertionError(name)
        files = sorted(p.name for p in out.iterdir())
        assert files == ['summary.json'] and not list(root.glob('.' + out.name + '.*'))
        assert json.loads((out / 'summary.json').read_text(encoding='utf-8'))['status'] == 'STOP'
        checks[name] = {'status': 'STOP', 'files': files, 'staging_removed': True}

    competing = root / 'io-competing-output'

    def concurrent_out(path, payload):
        result = save(path, payload)
        if path.name == 'events.csv':
            competing.mkdir()
            (competing / 'sentinel').write_text('keep', encoding='utf-8')
        return result

    with patch.object(Path, 'write_bytes', concurrent_out):
        try:
            runtime['write_outputs'](competing, [], [], [], {'status': 'PASS'})
        except runtime['Problem'] as error:
            assert error.detail['status'] == 'STOP'
        else:
            raise AssertionError('competing output overwritten')
    assert sorted(p.name for p in competing.iterdir()) == ['sentinel']
    assert (competing / 'sentinel').read_text(encoding='utf-8') == 'keep'
    assert not list(root.glob('.' + competing.name + '.*'))
    checks['competing_output'] = {'status': 'STOP', 'files': ['sentinel'], 'staging_removed': True}
    return {'checks': checks, 'case_count': len(checks)}


def main():
    with TemporaryDirectory(prefix='r22-independent-review-') as name:
        root = Path(name)
        statement = {'status': 'PASS', 'run_sha256': sha256(RUN.read_bytes()).hexdigest(),
                     'archive': archive(root), 'synthetic': synthetic(root), 'output_failures': output_failures(root),
                     'limit': 'CONDITIONAL_RIGHTS_ON_PREPARED_INPUTS_WITHOUT_R21_REFERENCE'}
        print(json.dumps(statement, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
