#!/usr/bin/env python3
"""Independent R19 Terra A check for the two fixed source tables."""
import csv
import hashlib
from collections import Counter, defaultdict
from pathlib import Path


OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[4]
ORDERS = 'research/hq_reviews/r18/orders.csv'
VOLUME = 'research/hq_reviews/r17/volume_2019_2020.csv'
SOURCES = 'research/hq_reviews/r19/sources.csv'
REVISION = '727361fafa4d591a7cccd5f6d6c50b38ee9994e1'
HASHES = {
    ORDERS: '7190e11cdfd095533342e19fd1773d8730f71b99472a0925e315fc247fae3134',
    VOLUME: '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0',
    SOURCES: '087cc0b96467efd3980941ad20ef2b473d25e5bd4147e19d4b1cf2ce150d1d84',
}
BOOKS = {'B': 'B', 'C': 'H', 'D': 'M'}
SIGNALS = set('''2019-12-31 2020-01-31 2020-02-28 2020-03-31 2020-04-30
2020-05-29 2020-06-30 2020-07-31 2020-08-31 2020-09-30 2020-10-30 2020-11-30'''.split())


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as handle:
        yield from csv.DictReader(handle)


def order_key(row):
    return row['series'], row['security_id'], row['signal'], row['lag']


def insert_unique(target, key, value):
    assert key not in target, ('duplicate', key)
    target[key] = value


def strict_unknown(row):
    assert row['strict_status'] == 'UNKNOWN', row.get('signal')
    assert row['strict_reason'] == 'first_publication_unverified', row.get('signal')


def reference_tables():
    for path, digest in HASHES.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
    inventory = Counter(
        (r['revision'], r['path'], r['sha256'])
        for r in read_csv(ROOT / SOURCES) if r['chat'] == 'Terra A'
    )
    assert inventory == Counter((REVISION, p, HASHES[p]) for p in (ORDERS, VOLUME)), inventory
    orders, volumes = {}, {}
    for row in read_csv(ROOT / ORDERS):
        if row['series'] in BOOKS:
            insert_unique(orders, order_key(row), (row['execution'], row['signed_order']))
    for row in read_csv(ROOT / VOLUME):
        if row['year'] == '2020' and row['series'] in BOOKS:
            insert_unique(volumes, order_key(row), (
                row['execution'], row['signed_order'], row['lag_status'], row['lag_volume'],
            ))
    assert orders.keys() == volumes.keys(), ('unmatched keys', orders.keys() ^ volumes.keys())
    assert Counter(k[0] for k in orders) == Counter(B=142, C=161, D=162)
    assert {k[2] for k in orders} == SIGNALS
    return orders, volumes


def check_rows(orders, volumes):
    observed = {}
    for row in read_csv(OUT / 'inputs.csv'):
        strict_unknown(row)
        assert (row['orders_source'], row['volume_source']) == (ORDERS, VOLUME)
        key = order_key(row)
        insert_unique(observed, key, (row['execution'], row['signed_order'], row['lag_status'], row['lag_volume']))
    assert observed.keys() == orders.keys(), ('output keys', observed.keys() ^ orders.keys())
    common = defaultdict(set)
    for key, (execution, quantity, status, q) in volumes.items():
        book, cusip, signal, lag = key
        assert orders[key] == (execution, quantity), key
        assert lag < signal < execution, key
        common[cusip, lag].add((signal, execution, status, q))
        assert observed[key] == (execution, quantity, status, q if status == 'Q_conditional' else ''), key
    assert len(common) == 213 and all(len(values) == 1 for values in common.values())
    pair_counts = Counter((cusip, lag) for _, cusip, _, lag in orders)
    assert sum(count > 1 for count in pair_counts.values()) == 165
    assert Counter(row[2] for row in volumes.values()) == Counter(
        Q_conditional=106, Q_late=8, no_nasdaq_row=254,
        outside_Q_zero=68, outside_Q_positive=25, unknown_missing_prior_symbol=4,
    )


def check_packages(volumes):
    groups = defaultdict(list)
    for (book, _, signal, _), (_, quantity, status, _) in volumes.items():
        groups[book, signal].append((abs(int(quantity)), status))
    seen = set()
    for row in read_csv(OUT / 'packages.csv'):
        book, signal = row['series'], row['signal']
        key = book, signal
        assert key not in seen, key
        seen.add(key)
        strict_unknown(row)
        assert row['policy'] == BOOKS[book], key
        assert (row['orders_source'], row['volume_source']) == (ORDERS, VOLUME), key
        items = groups[key]
        total = len(items), sum(q for q, _ in items)
        assert total == (int(row['denom_count']), int(row['denom_abs_shares'])), key
        split = {
            'Q_conditional': [i for i in items if i[1] == 'Q_conditional'],
            'Q_late': [i for i in items if i[1] == 'Q_late'],
            'other': [i for i in items if i[1] not in ('Q_conditional', 'Q_late')],
            'without_usable_Q': [i for i in items if i[1] != 'Q_conditional'],
        }
        for group, records in split.items():
            reasons = Counter(status for _, status in records)
            expected_reasons = '|'.join(f'{status}:{count}' for status, count in sorted(reasons.items()))
            assert row[group + '_reasons'] == expected_reasons, (key, group)
            assert len(records) == int(row[group + '_count']), (key, group)
            assert sum(q for q, _ in records) == int(row[group + '_abs_shares']), (key, group)
    assert seen == set(groups) == {(book, day) for book in BOOKS for day in SIGNALS}


def check_dates(volumes):
    all_pairs, covered_pairs = defaultdict(set), defaultdict(set)
    for (book, cusip, signal, lag), (_, _, status, _) in volumes.items():
        for scope in (book, 'union'):
            all_pairs[signal, scope].add((cusip, lag))
            if status == 'Q_conditional':
                covered_pairs[signal, scope].add((cusip, lag))
    seen, differences = set(), []
    for row in read_csv(OUT / 'dates.csv'):
        signal = row['signal']
        assert signal not in seen, signal
        seen.add(signal)
        strict_unknown(row)
        assert (row['orders_source'], row['volume_source']) == (ORDERS, VOLUME), signal
        union_n = len(covered_pairs[signal, 'union'])
        union_d = len(all_pairs[signal, 'union'])
        for scope in ('union', *BOOKS):
            n = len(covered_pairs[signal, scope])
            d = len(all_pairs[signal, scope])
            assert 0 <= n < d, (signal, scope, n, d)
            expected = str(n), str(d), f'{n}/{d}', 'INCOMPLETE'
            observed = tuple(row[f'{scope}_{col}'] for col in ('numerator', 'denominator', 'fraction', 'coverage'))
            assert observed == expected, (signal, scope, observed, expected)
            if scope in BOOKS and n * union_d != union_n * d:
                differences.append((signal, scope, f'{n}/{d}', f'{union_n}/{union_d}'))
    assert seen == SIGNALS and len(seen) == 12
    assert min(differences) == ('2019-12-31', 'B', '3/8', '3/14')


def main():
    if not __debug__:
        raise SystemExit('Independent check requires assertions enabled')
    orders, volumes = reference_tables()
    check_rows(orders, volumes)
    check_packages(volumes)
    check_dates(volumes)
    print('PASS 465/465 rows, 213 distinct pairs, 36 packages, 12 dates')
    print('PASS 0/12 complete union dates, 0/36 complete books, strict UNKNOWN')
    print('PASS first difference: 2019-12-31 B 3/8, union 3/14')


if __name__ == '__main__':
    main()
