#!/usr/bin/env python3
"""Проверка сохраненной поставки по входам, без нового построения"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq


def read(path):
    with path.open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decimal(value):
    return Decimal(value)


def verify(root, out):
    inputs = read(out / 'input_versions.csv')
    assert len(inputs) == 17 and all(r['status'] == 'MATCH' and r['expected_sha256'] == r['actual_sha256'] == sha(root / r['file']) for r in inputs)
    manifest = read(out / 'output_hashes.csv')
    assert len(manifest) == 12 and all(r['sha256'] == sha(out / r['file']) for r in manifest)
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    assert summary['source_revision'] == '9e22a7e13173ae7b35980c4b300721d85ccf4cf2'
    assert summary['status'] == 'STOP'

    base = root / 'research/hq_reviews/r25/inputs'
    windows = {r['signal']: r for r in read(base / 'windows.csv')}
    sessions = read(base / 'sessions.csv')
    universe = read(base / 'universe.csv')
    securities, days = defaultdict(set), defaultdict(set)
    for r in universe:
        securities[r['signal']].add(r['security_id'])
    for r in sessions:
        days[r['signal']].add(r['date'])
    expected_keys = {(sig, d, sid) for sig in windows for d in days[sig] for sid in securities[sig]}
    coverage = read(out / 'coverage.csv')
    output_keys = {(r['signal'], r['date'], r['security_id']) for r in coverage}
    assert len(expected_keys) == len(output_keys) == len(coverage) == 10319 and expected_keys == output_keys

    events = read(out / 'events.csv')
    off_grid = read(out / 'off_grid_events.csv')
    event_counts = Counter((r['signal'], r['date'], r['security_id']) for r in events)
    for r in coverage:
        key = (r['signal'], r['date'], r['security_id'])
        assert int(r['event_rows']) == event_counts[key]
        assert r['source_observation'] == ('REPORTED' if event_counts[key] else 'NO_SOURCE_ROW')
    assert len(events) == 152 and not off_grid
    assert len(read(out / 'repeated_events.csv')) == 0

    path = root / 'research/data_foundation/s04/development_path_events.parquet'
    table = pq.read_table(path, filters=[('date', '>', datetime(2019, 12, 31)),
                                         ('date', '<=', datetime(2020, 12, 30)),
                                         ('signal_date', 'in', [datetime.fromisoformat(x) for x in windows])])
    raw = Counter()
    for r in table.to_pylist():
        sig, day = r['signal_date'].date().isoformat(), r['date'].date().isoformat()
        sid = r['security_id']
        if sig not in windows or sid not in securities[sig] or not sig < day <= windows[sig]['end']:
            continue
        raw[(sig, day, sid, r['event_type'], r['event_status'],
             '' if r['cash_usd'] is None else str(r['cash_usd']),
             '' if r['split_ratio'] is None else str(r['split_ratio']),
             '' if r['payable_on'] is None else r['payable_on'].date().isoformat(),
             str(r['basis_failure']), str(r['cash_failure']))] += 1
    rendered = Counter((r['signal'], r['date'], r['security_id'], r['event_type'], r['source_status'],
                        r['source_cash_usd'], r['source_split_ratio'], r['scheduled_date'],
                        r['basis_failure'], r['cash_failure']) for r in events + off_grid)
    assert raw == rendered
    for r in events:
        if r['cash_per_share_usd']:
            assert r['usability'] == 'CONDITIONAL' and r['event_type'] == 'dividends'
            assert decimal(r['cash_per_share_usd']) == decimal(r['source_cash_usd'])
        if r['usability'] == 'STOP':
            assert r['cash_per_share_usd'] == '' and r['split_ratio'] == ''
        if not r['scheduled_date'] and r['usability'] == 'STOP':
            assert r['pay_after_window'] == r['pay_after_year'] == 'UNKNOWN'
        if r['event_type'] == 'splits' and r['usability'] == 'STOP':
            assert r['actual_payment'] == r['cash_available'] == 'UNKNOWN'
    issues = read(out / 'issues.csv')
    stopped = {(r['signal'], r['date'], r['security_id']) for r in issues if r['status'] == 'STOP'}
    assert all((r['signal'], r['date'], r['security_id']) in stopped for r in events if r['usability'] == 'STOP')
    assert Counter(r['status'] for r in issues) == {'STOP': 14, 'UNKNOWN': 408}

    calendar = [r for r in read(root / 'research/s04_next/daily_calendar.csv') if '2020-01-01' <= r['date'] <= '2020-12-30']
    candidates = sorted(r['date'] for r in calendar if r['candidate_standard_equity_settlement_day'] == '1')
    opens = sorted(r['date'] for r in calendar if r['xnys_trading_session'] == '1')
    sales = read(out / 'settlements.csv')
    assert len(sales) == 252 and {r['sale_date'] for r in sales} == {r['date'] for r in sessions} == set(opens)
    for r in sales:
        following = [d for d in candidates if d > r['sale_date']]
        due = following[1] if len(following) >= 2 else 'UNKNOWN'
        inclusive = next((d for d in opens if due != 'UNKNOWN' and d >= due), 'UNKNOWN')
        strict = next((d for d in opens if due != 'UNKNOWN' and d > due), 'UNKNOWN')
        assert (r['settlement_t_plus_2'], r['first_open_on_or_after'], r['first_open_strictly_after']) == (due, inclusive, strict)
        assert r['actual_cash_available'] == 'UNKNOWN'
    assert sum(r['settlement_t_plus_2'] == 'UNKNOWN' for r in sales) == 2
    assert sum(r['first_open_strictly_after'] == 'UNKNOWN' for r in sales) == 3

    counts = read(out / 'r21_counts.csv')
    assert [(r['signal'], r['old_events'], r['new_events'], r['matched_events'], r['status']) for r in counts] == [
        ('2019-12-31', '5', '5', '5', 'MATCH'), ('2020-01-31', '0', '0', '0', 'MATCH')]
    assert all(r['status'] == 'MATCH' for r in read(out / 'r21_check.csv'))
    links = read(out / 'short_linkage.csv')
    assert Counter((r['kind'], r['status']) for r in links) == {('entitlement', 'MATCH'): 15, ('payment', 'MATCH'): 9, ('open_right', 'MATCH'): 6}
    pilot = root / 'research/hq_reviews/r25/pilot/nominal'
    full = read(pilot / 'full/events.csv')
    def eventkey(model, day, sid, kind, origin, amount):
        return (model, day, sid, kind, origin, decimal(amount))
    full_keys = Counter(eventkey(r['model'], r['date'], r['security_id'], r['type'], r['origin'], r['amount_usd']) for r in full)
    linked_keys = Counter(eventkey(r['model'], r['date'], r['security_id'], 'dividend_' + r['kind'], r['origin'], r['saved_amount'])
                          for r in links if r['kind'] in ('entitlement', 'payment'))
    assert full_keys == linked_keys
    for r in links:
        if r['kind'] == 'entitlement':
            assert decimal(r['saved_amount']) == decimal(r['source_per_share']) * int(r['implied_integer_multiple'])
    assert sum(decimal(r['saved_amount']) == 0 for r in links if r['kind'] == 'entitlement') == 7
    assert sum(decimal(r['saved_amount']) == 0 for r in links if r['kind'] == 'payment') == 4
    def rightkey(r, amount_field):
        return (r['model'], r['security_id'], r['origin'], r['scheduled_date'], decimal(r[amount_field]))
    open_raw = read(pilot / 'full/open_rights.csv')
    assert Counter(rightkey(r, 'amount_usd') for r in open_raw) == Counter(rightkey(r, 'saved_amount') for r in links if r['kind'] == 'open_right')
    prefix = read(pilot / 'prefix/events.csv')
    assert Counter(eventkey(r['model'], r['date'], r['security_id'], r['type'], r['origin'], r['amount_usd']) for r in prefix) == Counter(
        eventkey(r['model'], r['date'], r['security_id'], r['type'], r['origin'], r['amount_usd']) for r in full if r['date'] <= '2020-01-31')
    prefix_open = read(pilot / 'prefix/open_rights.csv')
    for label in ('prefix', 'full'):
        plan = read(pilot / label / 'planned_open_rights.csv')
        assert all(r['signal'] == '2020-01-31' for r in plan)
        assert Counter(rightkey(r, 'amount_usd') for r in plan) == Counter(rightkey(r, 'amount_usd') for r in prefix_open)
    assert summary['counts']['prefix_rights_match'] is True
    print('PASS: хеши, 10319 ключей, источник событий, STOP, календарь, R21 и 15/9/6 связей')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: test_output.py ROOT_DIR OUTPUT_DIR')
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
