"""Повтор анализа ухода из X60 и потребности в сверке прежних прав."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import coverage_rows, transition_rows, window_tables, witnesses, year_table


BASE = '5560732d81101d50be68f4248427688fbb1d0b02'
CYCLE = 'research/hq_reviews/r106'
INPUTS = {'AGENTS.md', *(f'{CYCLE}/{name}' for name in (
    'ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R106.md', 'PLAN.md', 'README.md', 'shared/coverage.csv',
    'shared/transitions.csv', 'sol_3-paths.txt',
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
    shared = root / CYCLE / 'shared'
    coverage = coverage_rows(read_csv(shared / 'coverage.csv'))
    flows = transition_rows(coverage, read_csv(shared / 'transitions.csv'))
    windows, bounds, extra = window_tables(coverage, flows)
    years = year_table(coverage, flows)
    terminal = flows[-1]
    summary = {
        'base_revision': BASE, 'python': 'CPython 3.13', 'tested_python': 'CPython 3.13.16', 'inputs': versions,
        'full_calendar_months': len(coverage), 'terminal_signal': terminal,
        'windows': windows, 'conditional_holdings': bounds, 'extra_rights_checks': extra,
        'archive_account': 'STOP', 'proven_market_account_years': 0,
        'actual_retained_positions': 'UNKNOWN', 'actual_sale_or_accrual': 'UNKNOWN',
        'actual_receivable_amounts_and_dates': 'UNKNOWN', 'instrument_identity_across_spells': 'UNKNOWN',
    }
    tables = {'flows': flows, 'windows': windows, 'years': years, 'holdings_bounds': bounds,
              'attaining_arrangements': witnesses(flows), 'extra_rights_checks': extra}
    return summary, tables


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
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
