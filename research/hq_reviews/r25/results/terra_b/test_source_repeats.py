#!/usr/bin/env python3
"""Проверка дополнения по уже выявленным повторам"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq


def read(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text(value):
    if value is None:
        return ''
    return value.date().isoformat() if isinstance(value, datetime) else str(value)


def verify(root, audit):
    assert all(r['sha256'] == sha(root / r['file']) for r in read(audit / 'input_hashes.csv'))
    hashes = read(audit / 'output_hashes.csv')
    assert len(hashes) == 4 and all(r['sha256'] == sha(audit / r['file']) for r in hashes)
    assert not read(audit / 'issues.csv')
    summary = json.loads((audit / 'summary.json').read_text(encoding='utf-8'))
    assert (summary['groups'], summary['rows'], summary['identical_groups'], summary['included'],
            summary['excluded'], summary['issues'], summary['status']) == (5, 10, 5, 5, 5, 0, 'PASS')

    repeats = read(audit / 'source_repeats.csv')
    assert len(repeats) == 10
    grouped = defaultdict(list)
    for r in repeats:
        grouped[(r['date'], r['security_id'], r['event_type'])].append(r)
    assert len(grouped) == 5
    for group in grouped.values():
        assert len(group) == 2
        assert {r['selection'] for r in group} == {'IN_GRID', 'EXCLUDED_AFTER_WINDOW'}
        assert all(r['identical_except_signal'] == 'YES' and r['pair_in_universe'] == '1' for r in group)
        excluded = next(r for r in group if r['selection'] == 'EXCLUDED_AFTER_WINDOW')
        assert excluded['signal'] < excluded['window_end'] < excluded['date'] <= '2020-12-30'

    saved = read(root / 'research/hq_reviews/r25/results/terra_b/final/events.csv')
    selected = {(r['signal'], r['date'], r['security_id'], r['event_type']) for r in saved}
    for r in repeats:
        key = (r['signal'], r['date'], r['security_id'], r['event_type'])
        assert (key in selected) == (r['selection'] == 'IN_GRID')

    windows = read(root / 'research/hq_reviews/r25/inputs/windows.csv')
    identities = set(grouped)
    table = pq.read_table(root / 'research/data_foundation/s04/development_path_events.parquet', filters=[
        ('date', 'in', sorted({datetime.fromisoformat(r['date']) for r in repeats})),
        ('date', '>', datetime(2019, 12, 31)), ('date', '<=', datetime(2020, 12, 30)),
        ('signal_date', 'in', [datetime.fromisoformat(r['signal']) for r in windows]),
    ])
    fields = ['event_status', 'cash_usd', 'split_ratio', 'payable_on', 'basis_failure', 'cash_failure',
              'cash_source_grade', 'v1_security_id', 'source_symbol', 'event_evidence']
    raw = Counter()
    for r in table.to_pylist():
        day, sig = text(r['date']), text(r['signal_date'])
        key = (day, r['security_id'], r['event_type'])
        if key in identities and sig < day:
            raw[(*key, sig, *(text(r[f]) for f in fields))] += 1
    rendered = Counter((r['date'], r['security_id'], r['event_type'], r['signal'],
                        *(r[f] for f in fields)) for r in repeats)
    assert raw == rendered
    print('PASS: 5 групп, 10 точных копий источника, 5 исключены месячными границами')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: test_source_repeats.py ROOT_DIR AUDIT_DIR')
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
