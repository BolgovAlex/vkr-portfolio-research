"""Повтор учебного реестра и архивных агрегатов R104."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import archive_study, horizons
from teaching import MODES, OLD, call_examples, shift, simulate, totals_by_kind


BASE = 'abe9b4b8effe32f02f5b290f4a19a17b3858c54e'
R104 = 'research/hq_reviews/r104'
R103 = 'research/hq_reviews/r103'
EXPECTED_MONTHS = tuple(shift('1997-01', index) for index in range(300))
INPUTS = {
    'AGENTS.md',
    *(f'{R103}/{name}' for name in ('CONTRACT.md', 'results/sol_3/rights.py', 'shared/test_later.csv',
                                   'shared/test_signal.csv')),
    *(f'{R104}/{name}' for name in ('ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R104.md', 'PLAN.md', 'README.md',
                                   'reference/lags.csv', 'shared/gaps.csv', 'shared/later.csv',
                                   'shared/signal.csv', 'sol_3-paths.txt')),
}


def verify_inputs(root):
    manifest = root / R104 / 'sol_3.sha256'
    manifest_content = manifest.read_bytes()
    entries = [line.split(maxsplit=1) for line in manifest_content.decode('utf-8').splitlines()]
    if len(entries) != len(INPUTS) or {relative for _, relative in entries} != INPUTS:
        raise ValueError('STOP UNEXPECTED_INPUT_MANIFEST')
    files = {}
    for digest, relative in entries:
        with (root / relative).open('rb') as file:
            actual = hashlib.file_digest(file, 'sha256').hexdigest()
        if actual != digest:
            raise ValueError(f'STOP INPUT_SHA256_MISMATCH {relative}')
        files[relative] = actual
    return {'sha256_manifest': hashlib.sha256(manifest_content).hexdigest(),
            'sha256_paths': files[f'{R104}/sol_3-paths.txt'], 'sha256_files': files}


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as file:
        rows = csv.DictReader(file)
        for row in rows:
            if None in row or None in row.values():
                raise ValueError(f'STOP INVALID_CSV {path.name} {rows.line_num}')
            yield row


def units_only(rows):
    for row in rows:
        result = {'month': row['month']}
        for key in ('unit_a', 'unit_b'):
            value = row[key]
            if value and (not value.isascii() or not value.isdecimal()):
                raise ValueError(f'STOP INVALID_UNIT {row["month"]} {key}')
            result[key] = int(value) if value else None
        yield result


def teaching_summary(rows, comparisons, states, cases):
    result = {}
    for mode in MODES:
        subset = [row for row in rows if row['mode'] == mode]
        cash, pending = states[mode]
        confirmed = {key: sum(row[f'confirmed_{key}_micro'] for row in subset) for key in ('sale', 'right_a', 'right_b')}
        created = {key: sum(row[f'new_{key}_micro'] for row in subset) for key in ('sale', 'right_a', 'right_b')}
        if sum(confirmed.values()) != cash or sum(created.values()) != cash + sum(pending.values()):
            raise ValueError(f'STOP TEACHING_TOTALS_MISMATCH {mode}')
        result[mode] = {
            'recognized_micro': created, 'confirmed_micro': confirmed, 'confirmed_keys': sum(
                len(row['confirmed_keys'].split('|')) for row in subset if row['confirmed_keys']),
            'final_opening_cash_micro': cash, 'final_pending_micro': sum(pending.values()),
            'final_pending_by_kind_micro': totals_by_kind(pending), 'final_pending_claims_micro': pending,
            'final_nominal_micro': cash + sum(pending.values()),
        }
    affected = [row for row in comparisons if row['opening_cash_gap_micro'] > 0]
    return {
        'status': 'SYNTHETIC_ONLY', 'months': len(comparisons), 'fixed_prior_shares': OLD, 'initial_cash_micro': 0,
        'modes': result, 'openings_with_later_B': len(affected), 'largest_opening_cash_gap_micro': max(
            (row['opening_cash_gap_micro'] for row in affected), default=0),
        'first_delayed_opening': affected[0]['month'] if affected else None,
        'last_delayed_opening': affected[-1]['month'] if affected else None,
        'call_statuses': {row['case']: {'status': row['status'], 'reason': row['reason']} for row in cases},
    }


def case_table(cases):
    return [dict(case=row['case'], month=row['month'], cash_before_micro=row['cash'],
                 confirmed_keys='|'.join(row['confirmed']), opening_micro=row['opening'],
                 remaining_micro=None if row['pending'] is None else sum(row['pending'].values()),
                 nominal_micro=row['nominal'], status=row['status'], reason=row['reason']) for row in cases]


def calculate(root):
    inputs = verify_inputs(root)
    source = root / R104
    shared = source / 'shared'
    months = tuple(row['month'] for row in read_csv(shared / 'signal.csv'))
    if months != EXPECTED_MONTHS:
        raise ValueError('STOP TEACHING_CALENDAR_MISMATCH')
    timeline, comparisons, states = simulate(months, units_only(read_csv(shared / 'later.csv')))
    cases = call_examples()
    teaching = teaching_summary(timeline, comparisons, states, cases)
    gaps = list(read_csv(shared / 'gaps.csv'))
    if tuple(row['return_month'] for row in gaps) != EXPECTED_MONTHS:
        raise ValueError('STOP ARCHIVE_CALENDAR_MISMATCH')
    archive, years, lags, overlap, rights_bounds = archive_study(gaps, read_csv(source / 'reference/lags.csv'))
    if (archive['h60'], archive['missing']) != (113_429, 284):
        raise ValueError('STOP ARCHIVE_DENOMINATOR_MISMATCH')
    tables = {
        'months': timeline, 'cash_difference': comparisons, 'cases': case_table(cases),
        'archive_years': years, 'archive_lags': lags, 'overlap_bounds': overlap, 'rights_bounds': rights_bounds,
        'archive_horizons': horizons(archive),
    }
    summary = {'base_revision': BASE, 'python': 'CPython 3.13', 'tested_python': 'CPython 3.13.16',
               'inputs': inputs, 'teaching': teaching, 'archive': archive, 'long_account': 'STOP'}
    return summary, tables, cases


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
        if rows:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    try:
        summary, tables, cases = calculate(args.root)
    except (OSError, ValueError, KeyError) as error:
        reason = str(error).replace(str(args.root.resolve()), '.')
        status = 'UNKNOWN' if reason.startswith('UNKNOWN ') else 'STOP'
        write_json(args.output / 'summary.json', {'status': status, 'reason': reason, 'base_revision': BASE})
        print(f'{status} {reason}', file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f'{name}.csv', rows)
    write_json(args.output / 'summary.json', summary)
    write_json(args.output / 'call_examples.json', cases)
    from section import render
    (args.output / 'section.md').write_text(render(summary, tables), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
