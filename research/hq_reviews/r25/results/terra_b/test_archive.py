#!/usr/bin/env python3
"""Проверка сохраненного короткого опыта без исполнения сделок"""

import csv
import hashlib
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path


def read(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def amount(value):
    return Decimal(value)


def event_key(row, kind):
    return (row['model'], row['date'], row['security_id'], kind, row['origin'], amount(row['amount_usd']))


def right_key(row, amount_field='amount_usd'):
    return (row['model'], row['security_id'], row['origin'], row['scheduled_date'], amount(row[amount_field]))


def verify(root, result):
    pilot = Path('research/hq_reviews/r25/pilot/nominal')
    r21_first = Path('research/hq_reviews/r21/market/2019-12-31/events.csv')
    r21_second = Path('research/hq_reviews/r21/market/2020-01-31/events.csv')
    archived = [pilot / scope / f'{name}.csv' for scope in ('full', 'prefix')
                for name in ('events', 'open_rights', 'planned_open_rights')]
    manifest = {r['file']: r['sha256'] for r in read(result / 'output_hashes.csv')}
    assert sha(result / 'input_versions.csv') == manifest['input_versions.csv']
    assert sha(result / 'short_linkage.csv') == manifest['short_linkage.csv']
    versions = {r['file']: r for r in read(result / 'input_versions.csv')}
    for path in [r21_first, r21_second, *archived]:
        v = versions[str(path)]
        assert v['status'] == 'MATCH' and v['expected_sha256'] == v['actual_sha256'] == sha(root / path)

    source = read(root / r21_first)
    assert len(source) == 5 and not read(root / r21_second)
    assert all('2020-01-02' <= r['date'] <= '2020-01-31' for r in source)
    source_by_key = {(r['date'], r['security_id']): r for r in source}
    assert len(source_by_key) == len(source)

    full = read(root / pilot / 'full/events.csv')
    prefix = read(root / pilot / 'prefix/events.csv')
    rights = read(root / pilot / 'full/open_rights.csv')
    prefix_rights = read(root / pilot / 'prefix/open_rights.csv')
    plans = [read(root / pilot / scope / 'planned_open_rights.csv') for scope in ('full', 'prefix')]
    links = read(result / 'short_linkage.csv')
    entitlements = [r for r in full if r['type'] == 'dividend_entitlement']
    payments = [r for r in full if r['type'] == 'dividend_payment']
    assert len(full) == 24 and len(entitlements) == 15 and len(payments) == 9 and len(rights) == 6
    assert all(r['date'] <= '2020-02-03' for r in full)
    assert Counter((r['kind'], r['status']) for r in links) == {
        ('entitlement', 'MATCH'): 15, ('payment', 'MATCH'): 9, ('open_right', 'MATCH'): 6}

    full_events = Counter(event_key(r, r['type']) for r in full)
    saved_events = Counter((r['model'], r['date'], r['security_id'], 'dividend_' + r['kind'],
                            r['origin'], amount(r['saved_amount'])) for r in links if r['kind'] != 'open_right')
    assert full_events == saved_events
    assert Counter(right_key(r) for r in rights) == Counter(right_key(r, 'saved_amount') for r in links if r['kind'] == 'open_right')
    assert Counter(r['kind'] for r in links if amount(r['saved_amount']) == 0) == {
        'entitlement': 7, 'payment': 4, 'open_right': 3}

    by_entitlement, by_payment, by_right = defaultdict(list), defaultdict(list), defaultdict(list)
    for target, records in ((by_entitlement, entitlements), (by_payment, payments), (by_right, rights)):
        for r in records:
            target[(r['model'], r['security_id'], r['origin'])].append(r)
    entitlement_links = {(r['model'], r['security_id'], r['origin']): r for r in links if r['kind'] == 'entitlement'}
    assert len(by_entitlement) == len(entitlement_links) == 15
    for key, records in by_entitlement.items():
        assert len(records) == 1
        e, link = records[0], entitlement_links[key]
        reference = source_by_key[(e['origin'], e['security_id'])]
        assert e['date'] == e['origin'] and link['source_signal'] == '2019-12-31'
        assert amount(link['source_per_share']) == amount(reference['per_share_usd'])
        assert link['scheduled_date'] == reference['scheduled_date']
        assert amount(e['amount_usd']) == amount(reference['per_share_usd']) * int(link['implied_integer_multiple'])
        if reference['scheduled_date'] <= '2020-02-03':
            assert len(by_payment[key]) == 1 and not by_right[key]
            payment = by_payment[key][0]
            assert payment['date'] == reference['scheduled_date'] and amount(payment['amount_usd']) == amount(e['amount_usd'])
        else:
            assert len(by_right[key]) == 1 and not by_payment[key]
            right = by_right[key][0]
            assert right['scheduled_date'] == reference['scheduled_date'] and amount(right['amount_usd']) == amount(e['amount_usd'])
    assert set(by_payment).union(by_right) == set(by_entitlement)

    assert Counter(event_key(r, r['type']) for r in prefix) == Counter(
        event_key(r, r['type']) for r in full if r['date'] <= '2020-01-31')
    expected_prefix = Counter()
    for e in entitlements:
        ref = source_by_key[(e['origin'], e['security_id'])]
        if ref['scheduled_date'] > '2020-01-31':
            expected_prefix[(e['model'], e['security_id'], e['origin'], ref['scheduled_date'], amount(e['amount_usd']))] += 1
    assert Counter(right_key(r) for r in prefix_rights) == expected_prefix
    for plan in plans:
        assert all(r['signal'] == '2020-01-31' for r in plan)
        assert Counter(right_key(r) for r in plan) == expected_prefix
    print('PASS: R21 5+0, начисления 15, выплаты 9, открытые права 6, нулевые суммы 7/4/3')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: test_archive.py ROOT_DIR OUTPUT_DIR')
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
