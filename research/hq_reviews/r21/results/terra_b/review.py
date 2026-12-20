#!/usr/bin/env python3
"""Независимый расчет и проверка публичного интерфейса R21 Terra B"""
import csv
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
FIRST = 'market/2019-12-31/events.csv'
SECOND = 'market/2020-01-31/events.csv'
JAN = '2020-01-31'
FEB = '2020-02-03'
BOOKS = ('H', 'B', 'M')
KEY = ('model', 'signal', 'execution', 'security_id')
SYY, DG, VZ, LNT, PAYX = ('CUSIP.' + s for s in
                          ('871829107', '256677105', '92343V104', '018802108', '704326107'))


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode())))


def record(row):
    return (row['model'], row['date'], row['security_id'], row['type'],
            row['origin'], Fraction(row['amount_usd']))


def prefix_digests(fills, dates, through):
    keys = sorted(tuple(f[k] for k in KEY) for f in fills if f['execution'] <= through)
    days = [d['date'] for d in dates if d['date'] <= through]
    def digest(data):
        return sha256((json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n').encode()).hexdigest()
    assert len(set(keys)) == len(keys)
    return len(keys), digest(keys), len(days), digest(days)


def derive(fills, market, through):
    events, opened, holdings = set(), set(), {}
    for row in market:
        ex = row['date']
        pay = row['scheduled_date']
        security = row['security_id']
        rate = Fraction(row['per_share_usd'])
        if ex > through:
            continue
        for model in BOOKS:
            qty = sum(Fraction(f['archived_fill']) for f in fills
                      if f['model'] == model and f['security_id'] == security and f['execution'] < ex)
            holdings[model, security] = qty
            value = qty * rate
            events.add((model, ex, security, 'dividend_entitlement', ex, value))
            if pay <= through:
                events.add((model, pay, security, 'dividend_payment', ex, value))
            else:
                opened.add((model, security, ex, pay, qty, rate, value))
    return events, opened, holdings


def output_opened(raw):
    return {(r['model'], r['security_id'], r['origin'], r['scheduled_date'],
             Fraction(r['held_shares']), Fraction(r['per_share_usd']), Fraction(r['amount_usd']))
            for r in rows(raw)}


def write_rows(name, entries):
    with name.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=entries[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(entries)


def exercise(root):
    pens = {
        'calendar.csv': REPO / 'research/hq_reviews/r20/prefix/calendar.csv',
        'archive_fills.csv': REPO / 'research/hq_reviews/r20/prefix/archive_fills.csv',
        FIRST: REPO / 'research/hq_reviews/r21' / FIRST,
        SECOND: REPO / 'research/hq_reviews/r21' / SECOND,
    }
    source = {name: path.read_bytes() for name, path in pens.items()}
    for name, expected in {
        'calendar.csv': '3329901482e94b39564da635e467bf705964768b395d37dd34abfae957018a79',
        'archive_fills.csv': 'bace5bcf8806b601e24b77285ef5563a476ff5f463e1985585cf31bbe2f20cf7',
        FIRST: '3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a',
        SECOND: '7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24',
    }.items():
        assert sha256(source[name]).hexdigest() == expected
    fills, dates = rows(source['archive_fills.csv']), rows(source['calendar.csv'])
    market = rows(source[FIRST]) + rows(source[SECOND])
    jan_fills = [f for f in fills if f['execution'] <= JAN]
    jan_dates = [d for d in dates if d['date'] <= JAN]
    key_jan = prefix_digests(fills, dates, JAN)
    key_feb = prefix_digests(fills, dates, FEB)
    assert key_jan == (30, '65a0703711ca7a0e4fb1b5ec5cec9835b748d3033815bfdfeadd1a3e884e89a8',
                       22, '3d60302caeee5b690104ed4fa32b63092fbcc56a7c7ddc87ffd630e66f1333fb')
    assert key_feb == (67, 'b31c7701766dbf7681abe44764bba9c306ea288db2379e05716395a5f952cacd',
                       23, '04220ab88ca13e334abfafd1a1ef7c382acb41c5c734ad8ddadf303cffadef23')
    full, full_open, holdings = derive(fills, market, FEB)
    past, past_open, _ = derive(jan_fills, rows(source[FIRST]), JAN)
    assert all(holdings[m, s] == 0 for m in BOOKS for s in (SYY, LNT))
    assert holdings['B', VZ] == 0
    assert [holdings[m, PAYX] for m in BOOKS] == [116, 117, 117]

    def case(name, mutations=None, omitted=(), status='PASS'):
        inp = root / (name + '-in')
        out = root / (name + '-out')
        for path, raw in source.items():
            if path in omitted:
                continue
            target = inp / path
            target.parent.mkdir(parents=True, exist_ok=True)
            data = (mutations or {}).get(path)
            if data is None:
                target.write_bytes(raw)
            else:
                write_rows(target, data)
        result = subprocess.run([sys.executable, '-I', '-B', HERE / 'run.py', inp, out],
                                capture_output=True, text=True)
        assert result.returncode == (0 if status == 'PASS' else 2), (name, result.stderr)
        summary = json.loads((out / 'summary.json').read_text())
        assert summary['status'] == status, (name, summary)
        events_name = 'events.csv' if status == 'PASS' else 'partial_events.csv'
        assert (out / 'events.csv').exists() == (status == 'PASS')
        assert (out / 'open_rights.csv').exists() == (status == 'PASS')
        data = rows((out / events_name).read_bytes())
        observed = set(map(record, data))
        assert len(observed) == len(data), name
        print(name, status, len(data))
        return observed, summary, out

    observed, summary, out = case('full')
    assert observed == full and output_opened((out / 'open_rights.csv').read_bytes()) == full_open
    assert (summary['entitlements_known'], summary['payments_known'],
            summary['zero_amount_events_known']) == (15, 9, 11)
    assert summary['actual_account_credit'] == summary['event_source_completeness'] == 'UNKNOWN'
    assert len(full_open) == 6 and {x[3] for x in full_open} == {'2020-02-18', '2020-02-20'}
    def totals(opened):
        return [sum(r[-1] for r in opened if r[0] == m) for m in BOOKS]
    assert totals(full_open) == list(map(Fraction, ('71.92', '72.54', '72.54')))
    assert totals(past_open) == list(map(Fraction, ('150.64', '72.54', '152.49')))
    assert len(past_open) == 9
    observed_past, _, pout = case('physical_prefix', {'calendar.csv': jan_dates,
                                                       'archive_fills.csv': jan_fills}, (SECOND,))
    assert observed_past == past == {r for r in full if r[1] <= JAN}
    assert output_opened((pout / 'open_rights.csv').read_bytes()) == past_open
    permuted, _, _ = case('permuted', {'archive_fills.csv': fills[::-1], FIRST: market[::-1]})
    assert permuted == full
    new_fills = [dict(f, archived_fill='0', fill_price_usd='UNKNOWN') if f['execution'] > JAN else f
                 for f in fills]
    new_second = [dict(market[0], date=FEB, scheduled_date=FEB)]
    future, _, _ = case('changed_future', {'archive_fills.csv': new_fills, SECOND: new_second})
    assert {r for r in future if r[1] <= JAN} == past

    dg = next(i for i, f in enumerate(fills) if f['model'] == 'H' and f['security_id'] == DG)
    def replace_one(data, index, **changes):
        return data[:index] + [dict(data[index], **changes)] + data[index + 1:]
    zero_input = replace_one(jan_fills, dg, archived_fill='0')
    zero, _, _ = case('explicit_zero', {'archive_fills.csv': zero_input, 'calendar.csv': jan_dates}, (SECOND,))
    assert zero == derive(zero_input, market, JAN)[0]
    negative, negative_summary, _ = case('negative_holdings',
        {'archive_fills.csv': replace_one(fills, dg, archived_fill='0')}, status='STOP')
    assert negative_summary['first_issue']['field'] == 'held_shares'
    assert negative == derive(zero_input, market, FEB)[0]
    assert sum(r[0] == 'H' and r[2] == DG and r[-1] == 0 for r in zero) == 2

    initial = {r for r in full if r[2] == SYY}
    for name, changes, missing, status in (
        ('missing_key', {'archive_fills.csv': fills[:dg] + fills[dg + 1:]}, (), 'UNKNOWN'),
        ('missing_ledger', {}, ('archive_fills.csv',), 'UNKNOWN'),
        ('duplicate_key', {'archive_fills.csv': fills + [fills[dg]]}, (), 'STOP'),
    ):
        partial, diag, _ = case(name, changes, missing, status)
        assert partial == initial and diag['cutoff'] == FEB, (name, partial)
    unknown_qty, _, _ = case('unknown_quantity',
                             {'archive_fills.csv': replace_one(fills, dg, archived_fill='UNKNOWN')},
                             status='UNKNOWN')
    assert unknown_qty == {r for r in full if (r[0], r[2]) != ('H', DG)}
    unknown_rate, _, rout = case('unknown_rate', {FIRST: replace_one(market, 0, per_share_usd='UNKNOWN')},
                                 status='UNKNOWN')
    assert unknown_rate == full - initial
    assert all(r['amount_usd'] == 'UNKNOWN' for r in rows((rout / 'rights_diagnostics.csv').read_bytes())
               if r['security_id'] == SYY)
    no_second, _, sout = case('missing_second', omitted=(SECOND,), status='UNKNOWN')
    assert no_second == full
    assert output_opened((sout / 'partial_open_rights.csv').read_bytes()) == full_open

    late, _, _ = case('non_session_ex', {FIRST: replace_one(market, 0, date='2020-01-04')}, status='STOP')
    assert late == full - initial
    early, _, _ = case('pay_before_ex',
                       {FIRST: replace_one(market, 0, scheduled_date='2020-01-01')}, status='STOP')
    assert early == {r for r in full if not (r[2] == SYY and r[3] == 'dividend_payment')}
    equal_day = replace_one(market, 0, scheduled_date='2020-01-04')
    equal_day.append(dict(market[0], date='2020-01-03', scheduled_date='2020-01-04', per_share_usd='1/3'))
    two, _, _ = case('two_origins_non_session_payment', {FIRST: equal_day})
    assert two == derive(fills, equal_day, FEB)[0]
    h_payments = {(r[4], r[-1]) for r in two if r[:4] == ('H', '2020-01-04', SYY, 'dividend_payment')}
    assert h_payments == {('2020-01-02', Fraction(0)), ('2020-01-03', Fraction(95, 3))}
    vz = next(r for r in market if r['security_id'] == VZ)
    moved = dict(vz, date=FEB)
    day, _, _ = case('ex_on_execution', {FIRST: [r for r in market if r != vz], SECOND: [moved]})
    assert day == derive(fills, [r for r in market if r != vz] + [moved], FEB)[0]
    assert ('B', FEB, VZ, 'dividend_payment', FEB, Fraction(0)) in day

    displaced = replace_one(fills, dg, security_id='CUSIP.UNEXPECTED')
    partial, _, _ = case('replaced_key_same_count', {'archive_fills.csv': displaced}, status='UNKNOWN')
    assert partial == initial

    module = runpy.run_path(str(HERE / 'run.py'))
    original_write = Path.write_bytes
    def fail_diagnostics(path, data):
        if path.name == 'rights_diagnostics.csv':
            raise OSError('injected write failure')
        return original_write(path, data)
    io_out = root / 'io-error'
    with patch.object(Path, 'write_bytes', fail_diagnostics):
        try:
            module['write_outputs'](io_out, [], [], [], {'status': 'PASS'})
        except module['Problem'] as error:
            assert error.detail['status'] == 'STOP' and error.detail['field'] == 'output'
        else:
            raise AssertionError('expected STOP during output failure')
    assert not (io_out / 'events.csv').exists()
    assert json.loads((io_out / 'summary.json').read_text())['status'] == 'STOP'
    print('io_error STOP 0')

    print('Independent calculation and interface completed before reference read')
    reference = (REPO / 'research/hq_reviews/r21/all_events.csv').read_bytes()
    archived = (out / 'events.csv').read_bytes()
    assert set(map(record, rows(reference))) == full
    assert len(rows(reference)) == len(full)
    assert archived == reference
    print('Reference', len(full), sha256(reference).hexdigest())


if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        exercise(Path(temp))
