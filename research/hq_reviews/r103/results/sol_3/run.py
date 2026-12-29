"""Повтор архивной диагностики и изолированной учебной сверки R103."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import ArchiveError, archive_counts, episode_counts, shift
from example import teaching_examples


BASE = '30aab08ef3d072174b981a27ac89838aca43eb7d'
CYCLE = 'research/hq_reviews/r103'
YEARS = (25, 35, 40, 50)
INPUTS = {'AGENTS.md', *(f'{CYCLE}/{name}' for name in (
    'ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R103.md', 'PLAN.md', 'README.md', 'sol_3-paths.txt',
    'reference/after.csv.gz', 'reference/calendar.csv', 'reference/date_diff.csv', 'reference/series.csv.gz',
    'shared/coverage.csv', 'shared/test_later.csv', 'shared/test_signal.csv',
))}


def verify_inputs(root):
    manifest = root / CYCLE / 'sol_3.sha256'
    rows = [line.split(maxsplit=1) for line in manifest.read_text(encoding='utf-8').splitlines()]
    if len(rows) != len(INPUTS) or {relative for _, relative in rows} != INPUTS:
        raise ArchiveError('UNEXPECTED_INPUT_MANIFEST')
    versions = {}
    for digest, relative in rows:
        with (root / relative).open('rb') as file:
            actual = hashlib.file_digest(file, 'sha256').hexdigest()
        if actual != digest:
            raise ArchiveError(f'INPUT_SHA256_MISMATCH {relative}')
        versions[relative] = actual
    return versions


def read_csv(path):
    reader = gzip.open if path.suffix == '.gz' else open
    with reader(path, 'rt', encoding='utf-8', newline='') as file:
        rows = csv.DictReader(file)
        for row in rows:
            if None in row or None in row.values():
                raise ArchiveError(f'INVALID_CSV {path.name} {rows.line_num}')
            yield row


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
        if rows:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def known_total(rows, key):
    values = [row[key] for row in rows]
    return None if None in values else sum(values)


def coverage_window(rows, prefix):
    gaps = known_total(rows, f'{prefix}_no_end')
    if gaps is None or any(row[prefix] is None for row in rows):
        return 'UNKNOWN'
    if any(row[prefix] == 0 for row in rows):
        return 'EMPTY_POOL'
    return 'CLEAN' if gaps == 0 else 'GAP'


def rolling_windows(months):
    result = []
    for left in range(len(months) - 11):
        rows = months[left:left + 12]
        start, end = rows[0]['return_month'], rows[-1]['return_month']
        result.append({
            'first_return_month': start, 'last_return_month': end,
            'full_mask': int(all(row['full_mask'] for row in rows)),
            'p_status': coverage_window(rows, 'p'), 'h60_status': coverage_window(rows, 'h60'),
            'p_no_end': known_total(rows, 'p_no_end'), 'h60_no_end': known_total(rows, 'h60_no_end'),
            'p_exit_no_end': known_total(rows, 'p_exit_no_end'), 'h60_exit_no_end': known_total(rows, 'h60_exit_no_end'),
        })
    return result


def summarize_windows(windows, years, first_month):
    selected = [row for row in windows if row['first_return_month'] >= first_month]
    for mask, part in (('ALL', selected), ('FULL_MASK', [row for row in selected if row['full_mask']])):
        yield {
            'years': years, 'mask_scope': mask, 'windows': len(part),
            'p_clean': sum(row['p_status'] == 'CLEAN' for row in part),
            'p_gap': sum(row['p_status'] == 'GAP' for row in part),
            'p_unknown': sum(row['p_status'] == 'UNKNOWN' for row in part),
            'p_empty_pool': sum(row['p_status'] == 'EMPTY_POOL' for row in part),
            'h60_clean': sum(row['h60_status'] == 'CLEAN' for row in part),
            'h60_gap': sum(row['h60_status'] == 'GAP' for row in part),
            'h60_unknown': sum(row['h60_status'] == 'UNKNOWN' for row in part),
            'h60_empty_pool': sum(row['h60_status'] == 'EMPTY_POOL' for row in part),
            'both_clean': sum(row['p_status'] == row['h60_status'] == 'CLEAN' for row in part),
        }


def month_years(months, exits):
    by_year = defaultdict(list)
    results = []
    for row in months:
        by_year[row['return_month'][:4]].append(row)
    for year, rows in by_year.items():
        episodes = [row for row in exits if row['scope'] == 'Y50' and row['return_month'][:4] == year]
        results.append({
            'management_year': year, 'months': len(rows), 'full_mask_months': sum(row['full_mask'] for row in rows),
            'series_rows': known_total(rows, 'rows'), 'p_rows': known_total(rows, 'p'),
            'h60_known_months': sum(row['h60'] is not None for row in rows),
            'h60_rows': known_total(rows, 'h60'),
            **episode_counts(episodes),
            'p_no_end': known_total(rows, 'p_no_end'), 'p_exit_no_end': known_total(rows, 'p_exit_no_end'),
            'h60_no_end': known_total(rows, 'h60_no_end'), 'h60_exit_no_end': known_total(rows, 'h60_exit_no_end'),
        })
    return results


def summarize_horizons(months, exits, windows, years_table, empty_raw_month_end):
    horizons, window_summary = [], []
    for years in YEARS:
        rows = months[-12 * years:]
        first = rows[0]['return_month']
        yearly = [row for row in years_table if row['management_year'] >= first[:4]]
        episodes = [row for row in exits if row['scope'] == 'Y50' and row['return_month'] >= first]
        p_exits = [row for row in episodes if row['p'] == 1]
        h_exits = [row for row in episodes if row['h60'] == 1]
        row = {
            'years': years, 'first_return_month': first, 'last_return_month': rows[-1]['return_month'],
            'target_months': len(rows), 'raw_archive_month_end_present': sum(row['signal'] not in empty_raw_month_end for row in rows),
            'membership_months': sum(row['rows'] is not None for row in rows),
            'p_positive_months': sum((row['p'] or 0) > 0 for row in rows),
            'h60_known_months': sum(row['h60'] is not None for row in rows),
            'h60_unknown_months': sum(row['h60'] is None for row in rows),
            'h60_ge16_months': sum((row['h60'] or 0) >= 16 for row in rows),
            'h60_ge16_full_mask_months': sum((row['h60'] or 0) >= 16 and row['full_mask'] for row in rows),
            'full_years_h60_known': sum(year['h60_known_months'] == 12 for year in yearly),
            'full_years_h60_ge16': sum(all((row['h60'] or 0) >= 16 for row in rows[i:i + 12])
                                      for i in range(0, len(rows), 12)),
            'r103_archive_account_years_run': 0, 'archive_account_status': 'STOP',
            'p_rows': known_total(rows, 'p'), 'h60_rows_on_known_months': sum(row['h60'] or 0 for row in rows),
            'p_no_end_rows': known_total(rows, 'p_no_end'),
            'h60_no_end_rows_on_known_months': sum(row['h60_no_end'] for row in rows if row['h60_no_end'] is not None),
            'h60_unknown_close_end_months': sum(row['h60'] is not None and row['h60_no_end'] is None for row in rows),
            **episode_counts(episodes),
        }
        for cohort, pool in (('p', p_exits), ('h60_known', h_exits)):
            stats = episode_counts(pool)
            row.update({f'{cohort}_{key}': stats[key] for key in (
                'exits', 'exit_no_end', 'exit_no_end_spells', 'exit_no_end_series',
                'years_with_exit_no_end', 'top_five_management_years', 'return_observed',
            )})
        horizons.append(row)
        window_summary.extend(summarize_windows(windows, years, first))
    return horizons, window_summary


def recurrent_episodes(exits, appearances):
    groups = defaultdict(list)
    for row in exits:
        groups[row['series']].append(row)
    result = []
    for series, rows in sorted(groups.items()):
        observed_spells = {spell for _, spell in appearances[series]}
        if len(observed_spells) > 1:
            result.append({
                'series': series, 'observed_spells': len(observed_spells), 'observed_exits': len(rows),
                'observed_returns': sum(bool(row['return_observed_on']) for row in rows),
                'first_exit_month': rows[0]['return_month'], 'last_exit_month': rows[-1]['return_month'],
                'same_instrument_confirmed': 'UNKNOWN',
            })
    return result


def calculate(root):
    versions = verify_inputs(root)
    inputs = root / CYCLE
    ref = inputs / 'reference'
    coverage = list(read_csv(inputs / 'shared/coverage.csv'))
    actual = [(row['signal'][:7], row['return_month']) for row in coverage]
    expected = [(shift('1971-12', i), shift('1971-12', i + 1)) for i in range(600)]
    if actual != expected:
        raise ArchiveError('INVALID_ANNUAL_CALENDAR')
    months, exits, calendar, appearances = archive_counts(
        read_csv(ref / 'calendar.csv'), read_csv(ref / 'series.csv.gz'), read_csv(ref / 'after.csv.gz'), coverage)
    no_raw = {row['date'] for row in read_csv(ref / 'date_diff.csv') if row['xnys'] == '1' and row['in_archive'] == '0'}
    years = month_years(months, exits)
    windows = rolling_windows(months)
    horizons, window_summary = summarize_horizons(months, exits, windows, years, no_raw)
    episodes = recurrent_episodes(exits, appearances)
    example, cash, thresholds, details = teaching_examples()
    known_return_lags = [row['months_to_observed_return'] for row in exits if row['months_to_observed_return'] is not None]
    summary = {
        'base_revision': BASE, 'input_sha256': versions,
        'archive_mask_calculation': 'UNKNOWN' if any(row['outcome_status'] == 'UNKNOWN' for row in months) else 'OK',
        'archive_account': 'STOP', 'actual_rights_and_cash': 'UNKNOWN',
        'archive_exit_price_and_instrument_identity': 'UNKNOWN', 'cross_archive_episode_identity': 'UNKNOWN',
        'calendar_months': len(calendar), 'calendar_month_ends_in_archive_union': sum(day not in no_raw for day in calendar),
        'first_month_end_in_archive_union': next(day for day in calendar if day not in no_raw),
        'calendar_sessions_missing_from_archive_union': len(no_raw),
        'last_observation': next(reversed(calendar)), 'horizons': horizons, 'window_summary': window_summary,
        'archive_exits_including_warmup': episode_counts(exits),
        'observed_return_lag_months_range': [min(known_return_lags, default=None), max(known_return_lags, default=None)],
        'teaching': example,
    }
    tables = {'months': months, 'exits': exits, 'recurrent_episodes': episodes, 'years': years, 'horizons': horizons,
              'windows': windows, 'window_summary': window_summary, 'example': cash, 'thresholds': thresholds}
    return summary, tables, details


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    try:
        summary, tables, details = calculate(args.root)
    except (OSError, ValueError, KeyError) as error:
        reason = str(error).replace(str(args.root.resolve()), '.')
        write_json(args.output / 'summary.json', {'status': 'STOP', 'reason': reason, 'base_revision': BASE})
        print(f'STOP {reason}', file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f'{name}.csv', rows)
    write_json(args.output / 'summary.json', summary)
    write_json(args.output / 'example.json', details)
    from section import render
    (args.output / 'section.md').write_text(render(summary, tables), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
