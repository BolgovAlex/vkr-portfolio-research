"""Повтор анализа смены допуска и положительной цены по агрегатам R108."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import make_flows, month_axis, window_outputs, witnesses, year_outputs


BASE = '4ec07aa85de147d61ef600b8871ab3138ecef435'
CYCLE = 'research/hq_reviews/r108'
INPUTS = {'AGENTS.md', *(f'{CYCLE}/{name}' for name in (
    'ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R108.md', 'PLAN.md', 'README.md', 'reference/changes.csv',
    'shared/months.csv', 'sol_3-paths.txt',
))}


def verify_inputs(root):
    content = (root / CYCLE / 'sol_3.sha256').read_bytes()
    entries = [line.split(maxsplit=1) for line in content.decode('utf-8').splitlines()]
    if len(entries) != len(INPUTS) or {relative for _, relative in entries} != INPUTS:
        raise ValueError('STOP UNEXPECTED_INPUT_MANIFEST')
    files = {}
    for digest, relative in entries:
        with (root / relative).open('rb') as file:
            actual = hashlib.file_digest(file, 'sha256').hexdigest()
        if actual != digest:
            raise ValueError(f'STOP INPUT_SHA256_MISMATCH {relative}')
        files[relative] = actual
    return {'sha256_manifest': hashlib.sha256(content).hexdigest(),
            'sha256_paths': files[f'{CYCLE}/sol_3-paths.txt'], 'sha256_files': files}


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as file:
        rows = csv.DictReader(file)
        for row in rows:
            if None in row or None in row.values():
                raise ValueError(f'STOP INVALID_CSV {path.name} {rows.line_num}')
            yield row


def calculate(root):
    versions = verify_inputs(root)
    source = root / CYCLE
    months = month_axis(read_csv(source / 'shared/months.csv'))
    flows = make_flows(months, read_csv(source / 'reference/changes.csv'))
    transitions, details, baskets, peaks = window_outputs(flows)
    years, boundaries = year_outputs(flows)
    summary = {
        'base_revision': BASE, 'python': 'CPython 3.13', 'tested_python': 'CPython 3.13.16', 'inputs': versions,
        'first_month': months[0], 'terminal_without_outgoing_pair': flows[-1], 'windows': details,
        'basket_bounds': baskets, 'peaks': peaks,
        'calculation_status': 'AGGREGATE_DIAGNOSTIC' if all(row['status'] == 'OK' for row in flows[:-1]) else 'UNKNOWN',
        'actual_sales_liquidations_or_receivables': 'UNKNOWN', 'actual_cash_amounts_and_dates': 'UNKNOWN',
        'archive_account': 'STOP', 'proven_market_account_years': 0,
    }
    tables = {'transitions': transitions, 'flows': flows, 'transition_details': details, 'years': years,
              'baskets': baskets, 'peaks': peaks, 'year_boundaries': boundaries, 'attaining_baskets': witnesses(flows)}
    return summary, tables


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
        summary, tables = calculate(args.root)
    except (OSError, ValueError, KeyError) as error:
        reason = str(error).replace(str(args.root.resolve()), '.')
        status = 'UNKNOWN' if reason.startswith('UNKNOWN ') else 'STOP'
        write_json(args.output / 'summary.json', {'status': status, 'reason': reason, 'base_revision': BASE})
        print(reason if reason.startswith(status + ' ') else f'{status} {reason}', file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f'{name}.csv', rows)
    write_json(args.output / 'summary.json', summary)
    from section import render
    (args.output / 'section.md').write_text(render(summary, tables), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
