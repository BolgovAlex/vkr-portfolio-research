#!/usr/bin/env python3
"""Повторы в исходных снимках для уже сохраненных событий, без годовой сборки"""

import csv
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq


BASE = 'research/hq_reviews/r25'
INPUTS = {
    f'{BASE}/inputs/windows.csv': 'a5c8444af90bb1e44559f5d6c3e30a7763cd05907ef167ea607e8c8a8a998b28',
    f'{BASE}/inputs/universe.csv': '07316f2db0fd99e5665af3087a6ba930dc42e03f62eb1a5936359d5dac99bdf6',
    'research/data_foundation/s04/development_path_events.parquet': '24b3bbbd1af40d7767f9c3721b8045fe78c9287c1fef4f897899675dabca6026',
    f'{BASE}/results/terra_b/final/events.csv': '1c4354a5dc756bc3ffd093c1dd03cf67be4d31745a3ac142cc2f4fad3ea1e592',
}
FIELDS = ('date security_id event_type signal window_end selection pair_in_universe '
          'event_status cash_usd split_ratio payable_on basis_failure cash_failure '
          'cash_source_grade v1_security_id source_symbol event_evidence identical_except_signal').split()


def rows(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def write(path, fields, records):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text(value):
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value)


def main(root, output):
    for path, expected in INPUTS.items():
        if digest(root / path) != expected:
            raise ValueError(f'не совпал хеш входа: {path}')
    saved = rows(root / f'{BASE}/results/terra_b/final/events.csv')
    if len(saved) != 152:
        raise ValueError('ожидались 152 сохраненных события')
    windows = {r['signal']: r['end'] for r in rows(root / f'{BASE}/inputs/windows.csv')}
    pairs = {(r['signal'], r['security_id']) for r in rows(root / f'{BASE}/inputs/universe.csv')}
    identities = {(r['date'], r['security_id'], r['event_type']) for r in saved}
    selected = {(r['signal'], r['date'], r['security_id'], r['event_type']) for r in saved}
    event_dates = sorted({datetime.fromisoformat(r['date']) for r in saved})
    table = pq.read_table(root / 'research/data_foundation/s04/development_path_events.parquet', filters=[
        ('date', '>', datetime(2019, 12, 31)), ('date', '<=', datetime(2020, 12, 30)),
        ('date', 'in', event_dates), ('signal_date', 'in', [datetime.fromisoformat(s) for s in windows]),
    ])
    groups = defaultdict(list)
    for source in table.to_pylist():
        sig, day = text(source['signal_date']), text(source['date'])
        identity = (day, source['security_id'], source['event_type'])
        if identity in identities and sig < day:
            groups[identity].append(source)

    repeated, issues = [], []
    group_count = equal_count = 0
    for (day, sid, kind), group in sorted(groups.items()):
        if len({text(r['signal_date']) for r in group}) < 2:
            continue
        group_count += 1
        signatures = {tuple((k, text(v)) for k, v in sorted(r.items()) if k != 'signal_date') for r in group}
        equal = len(signatures) == 1
        equal_count += int(equal)
        for r in sorted(group, key=lambda x: text(x['signal_date'])):
            sig = text(r['signal_date'])
            in_universe = (sig, sid) in pairs
            if (sig, day, sid, kind) in selected:
                selection = 'IN_GRID'
            elif not in_universe:
                selection = 'EXCLUDED_UNIVERSE'
            elif day > windows[sig]:
                selection = 'EXCLUDED_AFTER_WINDOW'
            else:
                selection = 'EXCLUDED_OTHER'
            repeated.append(dict(date=day, security_id=sid, event_type=kind, signal=sig,
                                 window_end=windows[sig], selection=selection,
                                 pair_in_universe=str(int(in_universe)), event_status=text(r['event_status']),
                                 cash_usd=text(r['cash_usd']), split_ratio=text(r['split_ratio']),
                                 payable_on=text(r['payable_on']), basis_failure=text(r['basis_failure']),
                                 cash_failure=text(r['cash_failure']), cash_source_grade=text(r['cash_source_grade']),
                                 v1_security_id=text(r['v1_security_id']), source_symbol=text(r['source_symbol']),
                                 event_evidence=text(r['event_evidence']),
                                 identical_except_signal='YES' if equal else 'NO'))
        included = sum((text(r['signal_date']), day, sid, kind) in selected for r in group)
        if not equal or included != 1:
            issues.append(dict(date=day, security_id=sid, event_type=kind, status='STOP',
                               reason='различаются копии источника или число включенных копий не равно единице',
                               impact='зависимое событие требует отдельной проверки',
                               unblock='сверить исходные срезы и идентичность события'))
    summary = dict(source_revision='9e22a7e13173ae7b35980c4b300721d85ccf4cf2',
                   checked_result_revision='f006eb3da413557dfdf4c0b83d99bf3cc792591b',
                   groups=group_count, rows=len(repeated), identical_groups=equal_count,
                   included=sum(r['selection'] == 'IN_GRID' for r in repeated),
                   excluded=sum(r['selection'] != 'IN_GRID' for r in repeated), issues=len(issues),
                   status='STOP' if issues else 'PASS')
    output.mkdir(parents=True, exist_ok=False)
    write(output / 'source_repeats.csv', FIELDS, repeated)
    write(output / 'issues.csv', 'date security_id event_type status reason impact unblock'.split(), issues)
    write(output / 'input_hashes.csv', ['file', 'sha256'],
          [dict(file=path, sha256=value) for path, value in INPUTS.items()])
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    write(output / 'output_hashes.csv', ['file', 'sha256'],
          [dict(file=p.name, sha256=digest(p)) for p in sorted(output.iterdir()) if p.is_file()])
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: check_source_repeats.py ROOT_DIR NEW_OUTPUT_DIR')
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
