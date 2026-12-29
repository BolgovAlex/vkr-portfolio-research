"""Повтор анализа входов, возвратов и уходов по агрегатам R107."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import boundary_table, breadth_axis, make_flows, percent, total, window_study, year_study


BASE = '41c6a3e63de62241b6c69bc1e7a25a1d239f1636'
CYCLE = 'research/hq_reviews/r107'
INPUTS = {'AGENTS.md', *(f'{CYCLE}/{name}' for name in (
    'ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R107.md', 'METADATA_STOP.md', 'PLAN.md', 'README.md',
    'reference/changes.csv', 'reference/windows.csv', 'shared/breadth.csv', 'sol_3-paths.txt',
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


def long_horizon_25(turnover, by_year):
    shallow, deep = (next(row for row in turnover if row['years'] == 25 and row['depth'] == depth) for depth in (1, 62))
    known_years = [row for row in by_year if row['lost62'] is not None]
    peak = max(known_years, key=lambda row: row['lost62'], default=None)
    return {
        'pairs': deep['pairs'], 'lost1': shallow['lost'], 'lost62': deep['lost'],
        'at_start1': shallow['at_start'], 'at_start62': deep['at_start'],
        'share_long_departures_pct': percent(deep['lost'], shallow['lost']),
        'share_long_initial_keys_pct': percent(deep['at_start'], shallow['at_start']),
        'loss_rate1_pct': percent(shallow['lost'], shallow['at_start']),
        'loss_rate62_pct': percent(deep['lost'], deep['at_start']),
        'pairs_with_long_departures': total(by_year, 'pairs_with_long_departures'),
        'peak_known_year': peak['management_year'] if peak else None,
        'peak_known_lost62': peak['lost62'] if peak else None,
    }


def calculate(root):
    versions = verify_inputs(root)
    cycle = root / CYCLE
    breadth = breadth_axis(read_csv(cycle / 'shared/breadth.csv'))
    flows = make_flows(breadth, read_csv(cycle / 'reference/changes.csv'))
    turnover, entries = window_study(breadth, flows, read_csv(cycle / 'reference/windows.csv'))
    years = year_study(flows)
    boundaries = boundary_table(flows)
    summary = {
        'base_revision': BASE, 'python': 'CPython 3.13', 'tested_python': 'CPython 3.13.16', 'inputs': versions,
        'first_month_in_presence_prehistory': '1966-11', 'first_signal_month': breadth[0]['ym'],
        'last_signal_month': breadth[-1]['ym'], 'final_management_month_label': breadth[-1]['return_month'],
        'calendar_signals': len(breadth), 'terminal_without_outgoing_pair': flows[-1],
        'first_signal_state': breadth[0], 'last_signal_state': breadth[-1], 'turnover': turnover,
        'entry_windows': entries, 'long_history_departures_25y': long_horizon_25(turnover, years),
        'status': 'UNKNOWN' if any(row['status'] != 'OK' for row in entries) else 'AGGREGATE_DIAGNOSTIC',
        'metadata_assumption_physical_end': 'STOP',
        'metadata_stop_reason': 'MONTH_METADATA_EXTENDS_BEYOND_STATED_RELEASE_BOUNDARY',
        'market_account': 'STOP', 'proven_market_account_years': 0,
        'trade_or_delisting': 'UNKNOWN', 'actual_rights_and_amounts': 'UNKNOWN', 'cash_confirmation_timing': 'UNKNOWN',
    }
    tables = {'flows': flows, 'turnover': turnover, 'entries': entries, 'long_exits_by_year': years,
              'year_boundaries': boundaries}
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
