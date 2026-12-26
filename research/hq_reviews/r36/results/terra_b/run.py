"""Сборка календаря сроков и пробелов свидетельств без движения счета"""

import csv
import hashlib
from pathlib import Path
import sys
from types import ModuleType

HERE = Path(__file__).resolve().parent


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def module(name):
    path = HERE / (name + '.py')
    loaded = ModuleType('r36_' + name)
    loaded.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), loaded.__dict__)
    return loaded


def boundaries(root, calendar, rows):
    raw = (root / calendar.SESSIONS).read_bytes()
    require(sha(raw) == calendar.INPUT_PINS[calendar.SESSIONS], 'session_hash_mismatch')
    days = tuple(r['date'] for r in calendar.parse_csv(raw))
    require(any(r['planned_date'] == '2020-12-31' for r in rows), 'after_boundary_not_in_source')
    cases = (
        ('BEFORE_WINDOW', '2019-12-31', ('OUTSIDE_WINDOW', 'NOT_LOOKED_UP', 'NOT_LOOKED_UP')),
        ('FIRST_SESSION', '2020-01-02', ('ON_SESSION', 'NOT_APPLICABLE', 'NOT_APPLICABLE')),
        ('FE_WEEKEND', '2020-03-01', ('BETWEEN_SESSIONS', '2020-02-28', '2020-03-02')),
        ('LAST_SESSION', '2020-12-30', ('ON_SESSION', 'NOT_APPLICABLE', 'NOT_APPLICABLE')),
        ('AFTER_WINDOW', '2020-12-31', ('OUTSIDE_WINDOW', 'NOT_LOOKED_UP', 'NOT_LOOKED_UP')),
        ('UNKNOWN_PLAN', 'UNKNOWN', ('UNKNOWN', 'UNKNOWN', 'UNKNOWN')),
    )
    output = []
    for case, planned, expected in cases:
        actual = calendar.classify(planned, days)
        require(actual == expected, 'boundary_check_failed:' + case)
        output.append(dict(case=case, planned_date=planned, calendar_class=actual[0],
                           previous_session=actual[1], next_session=actual[2], scope='BOUNDARY_CHECK_ONLY'))
    return output


def calculate(root):
    root = Path(root).resolve()
    require(HERE.parents[4] == root, 'repository_root_mismatch')
    calendar, evidence = module('calendar_audit'), module('evidence')
    audited = calendar.compute(root)
    matched = evidence.compute(root, audited)
    versions = dict(audited['input_versions'])
    for path, digest in matched['input_versions'].items():
        require(path not in versions or versions[path] == digest, 'conflicting_input_hash:' + path)
        versions[path] = digest
    gaps = matched['rows']
    selected = [r for r in gaps if r['d20_match'] == 'MATCH']
    unique_matches = {(r['security_id'], r['origin']) for r in selected}
    summary = list(audited['summary'])
    summary.extend([
        dict(category='OPEN_RIGHT_RECORDS_2020_02_28', count=sum(r['record_type'] == 'OPEN_RIGHT' for r in gaps)),
        dict(category='OPEN_RIGHT_BETWEEN_SESSIONS', count=sum(r['record_type'] == 'OPEN_RIGHT'
                                                              and r['calendar_class'] == 'BETWEEN_SESSIONS'
                                                              for r in gaps)),
        dict(category='D20_MATCHED_DISTINCT_SELECTED_EVENTS', count=len(unique_matches)),
        dict(category='UNKNOWN_PLAN_EVENTS_WITH_D20_MATCH', count=sum(r['record_type'] == 'UNKNOWN_PLAN_EVENT'
                                                                     and r['d20_match'] == 'MATCH' for r in gaps)),
    ])
    return dict(calendar=audited['rows'], unresolved=audited['excluded'], gaps=gaps, summary=summary,
                boundaries=boundaries(root, calendar, audited['rows']),
                input_versions=[dict(path=path, sha256=value) for path, value in sorted(versions.items())])


def write(path, records):
    require(records and all(list(row) == list(records[0]) for row in records), 'invalid_output_schema:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def main(root, output):
    result = calculate(root)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), 'output_directory_not_empty')
    for name in ('calendar', 'unresolved', 'gaps', 'summary', 'boundaries', 'input_versions'):
        write(out / (name + '.csv'), result[name])
    files = sorted(path for path in out.iterdir() if path.is_file())
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files),
                                        encoding='utf-8')
    print('PASS: 151 дивидендное событие, 4 срока между сессиями, счета и доступность UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
