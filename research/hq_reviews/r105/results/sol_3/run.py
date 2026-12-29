"""Повтор проверки требований TEST и архивного разложения выходов R105."""

import argparse
import csv
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import bounds_examples, summarize_archive
from teaching import MODES, OLD, SALE_STEPS, actual_fixture_exit, right_on_sale_step, split_claims, tape


BASE = 'c149f0d5b86a157edb05fea0cfa69230edfce191'
R105 = 'research/hq_reviews/r105'
R104 = 'research/hq_reviews/r104'
INPUTS = {
    'AGENTS.md',
    *(f'{R104}/{name}' for name in ('CONTRACT.md', 'results/sol_3/rights.py', 'shared/gaps.csv')),
    *(f'{R105}/{name}' for name in ('ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R105.md', 'PLAN.md', 'README.md',
                                   'fixture.py', 'shared/flows.csv', 'sol_3-paths.txt')),
}


def verify_inputs(root):
    manifest_content = (root / R105 / 'sol_3.sha256').read_bytes()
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
            'sha256_paths': files[f'{R105}/sol_3-paths.txt'], 'sha256_files': files}


def load_fixture(root):
    spec = spec_from_file_location('r105_fixture', root / R105 / 'fixture.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as file:
        rows = csv.DictReader(file)
        for row in rows:
            if None in row or None in row.values():
                raise ValueError(f'STOP INVALID_CSV {path.name} {rows.line_num}')
            yield row


def tape_summary(rows, comparisons, end_claims):
    modes = {}
    for mode in MODES:
        subset = [row for row in rows if row['mode'] == mode]
        final = subset[-1]
        paid = {kind: sum(row[f'paid_{kind}_micro'] for row in subset) for kind in ('rights', 'sales')}
        new = {kind: sum(row[f'new_{kind}_micro'] for row in subset) for kind in ('rights', 'sales')}
        terminal = split_claims(end_claims[mode])
        if (paid['rights'] + terminal['D'] != new['rights'] or paid['sales'] + terminal['S'] != new['sales']
                or sum(paid.values()) != final['opening_cash_micro']):
            raise ValueError(f'STOP TAPE_TOTAL_RECONCILIATION {mode}')
        modes[mode] = {
            'new_micro': new, 'paid_micro': paid, 'opening_cash_at_599_micro': final['opening_cash_micro'],
            'pending_at_599_micro': terminal, 'end_nominal_micro': final['end_nominal_micro'],
            'end_claims_micro': dict(sorted(end_claims[mode].items())),
            'paid_keys': sum(len(row['paid_keys'].split('|')) for row in subset if row['paid_keys']),
            'steps_with_rights_carried_after_opening': sum(row['carried_rights_micro'] > 0 for row in subset),
            'max_rights_carried_after_opening_micro': max(row['carried_rights_micro'] for row in subset),
        }
    differences = [row for row in comparisons if row['next_minus_even_micro']]
    maximum = max((row['next_minus_even_micro'] for row in differences), default=0)
    return {'status': 'SYNTHETIC_ONLY', 'steps': len(comparisons), 'fixed_prior_shares': OLD,
            'synthetic_sale_steps': SALE_STEPS, 'modes': modes, 'different_openings': len(differences),
            'opening_cash_gap_max_micro': maximum,
            'first_max_gap_step': next((row['step'] for row in differences if row['next_minus_even_micro'] == maximum), None),
            'opening_cash_gap_terminal_micro': comparisons[-1]['next_minus_even_micro'],
            'nominal_matches_steps': len(comparisons)}


def calculate(root):
    versions = verify_inputs(root)
    fixture = load_fixture(root)
    rows, comparisons, end_claims = tape(fixture)
    teaching = tape_summary(rows, comparisons, end_claims)
    examples = {'membership_exit': actual_fixture_exit(fixture), 'right_on_sale_step': right_on_sale_step(fixture)}
    terminal = None
    for gap in read_csv(root / R104 / 'shared/gaps.csv'):
        if gap['return_month'] == '2021-12':
            if terminal is not None:
                raise ValueError('STOP DUPLICATE_TERMINAL_GAP_ROW')
            terminal = gap
    if terminal is None:
        raise ValueError('UNKNOWN TERMINAL_GAP_ROW 2021-12')
    archive, months, years, boundary = summarize_archive(read_csv(root / R105 / 'shared/flows.csv'), terminal)
    tables = {'steps': rows, 'cash_difference': comparisons, 'archive_months': months, 'archive_years': years,
              'archive_boundary': boundary, 'conditional_bounds': bounds_examples()}
    summary = {'base_revision': BASE, 'python': 'CPython 3.13', 'tested_python': 'CPython 3.13.16',
               'inputs': versions, 'teaching': teaching, 'archive': archive, 'fixture_examples': examples}
    return summary, tables, examples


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
        summary, tables, examples = calculate(args.root)
    except (OSError, ValueError, KeyError) as error:
        reason = str(error).replace(str(args.root.resolve()), '.')
        status = 'UNKNOWN' if reason.startswith('UNKNOWN ') else 'STOP'
        write_json(args.output / 'summary.json', {'status': status, 'reason': reason, 'base_revision': BASE})
        print(reason if reason.startswith(status + ' ') else f'{status} {reason}', file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f'{name}.csv', rows)
    write_json(args.output / 'summary.json', summary)
    write_json(args.output / 'fixture_exit.json', examples)
    from section import render
    (args.output / 'section.md').write_text(render(summary, tables), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
