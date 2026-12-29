"""Диагностика прав и кассы на подготовленных масках R102."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from exit_registry import InputError, build_registry, shift_month  # noqa: E402
from example import teaching_examples  # noqa: E402


BASE = '4afdfa727c84db6fefa8a0b36273502a7303264c'
R102 = 'research/hq_reviews/r102'
TIMELINE = 'research/hq_reviews/r101/shared/timeline.csv'
MANIFEST = f'{R102}/sol_3.sha256'
YEARS = (25, 35, 40, 50)
MONETARY_FIELDS = ('available_micro', 'rights_open_micro', 'sales_open_micro', 'credited_blocked_micro')
INPUT_PATHS = {
    'AGENTS.md', TIMELINE,
    *(f'{R102}/{name}' for name in ('ADMISSION.md', 'CONTRACT.md', 'HQ_REVIEW_R102.md', 'PLAN.md',
                                   'README.md', 'reference/after.csv.gz', 'reference/calendar.csv',
                                   'reference/series.csv.gz', 'sol_3-paths.txt')),
}


def check_versions(root):
    entries = [line.split(maxsplit=1) for line in (root / MANIFEST).read_text(encoding='utf-8').splitlines()]
    if len(entries) != len(INPUT_PATHS) or {relative for _, relative in entries} != INPUT_PATHS:
        raise InputError('UNEXPECTED_INPUT_MANIFEST')
    versions = {}
    for digest, relative in entries:
        with (root / relative).open('rb') as file:
            actual = hashlib.file_digest(file, 'sha256').hexdigest()
        if digest != actual:
            raise InputError(f'INPUT_SHA256_MISMATCH {relative}')
        versions[relative] = actual
    return versions


def read_csv(path):
    reader = gzip.open if path.suffix == '.gz' else open
    with reader(path, 'rt', encoding='utf-8', newline='') as file:
        rows = csv.DictReader(file)
        for row in rows:
            if None in row or None in row.values():
                raise InputError(f'MALFORMED_CSV {path.name} {rows.line_num}')
            yield row


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def groups(months):
    yield 'Y25', months
    yield 'EARLY_37', [row for row in months if row['month'] <= '1999-12']
    yield 'CRISIS_2008_2009', [row for row in months if '2008' <= row['return_month'][:4] <= '2009']
    by_year = defaultdict(list)
    for row in months:
        by_year[row['return_month'][:4]].append(row)
    for year, rows in sorted(by_year.items()):
        yield f'YEAR_{year}', rows


def followup_numbers(requests, horizon):
    rows = [row for row in requests if row['followup_months'] == horizon]
    return {
        f'h{horizon}_old_absent_no_return': sum(row['followup'] == 'OLD_SPELL_ABSENT_NO_RETURN_SEEN' for row in rows),
        f'h{horizon}_new_spell_seen': sum(row['followup'] == 'NEW_SPELL_SEEN' for row in rows),
        f'h{horizon}_censored': sum(row['right_censored'] for row in rows),
        f'h{horizon}_cross_year_requested': sum(row['cross_year_requested'] for row in rows),
        f'h{horizon}_cross_year_observed': sum(row['cross_year_observed'] for row in rows),
    }


def group_coverage(months, exits, requests, pools):
    result = []
    signal_by_month = {signal[:7]: signal for signal in pools}
    for period, slice_rows in groups(months):
        slice_months = {row['month'] for row in slice_rows}
        grouped_exits = [row for row in exits if row['signal'][:7] in slice_months]
        grouped_requests = [row for row in requests if row['signal'][:7] in slice_months]
        slice_pools = [pools[signal_by_month[month]] for month in sorted(slice_months)]
        for cohort in ('ALL', 'P'):
            keys = grouped_exits if cohort == 'ALL' else [row for row in grouped_exits if row['p'] == 1]
            followup = grouped_requests if cohort == 'ALL' else [row for row in grouped_requests if row['p'] == 1]
            gaps = [row for row in keys if row['close_end'] == 0]
            concentration = Counter(row['month_end'][:7] for row in gaps)
            top = sorted(concentration, key=lambda month: (-concentration[month], month))[:5]
            result.append({
                'period': period, 'cohort': cohort, 'months': len(slice_rows),
                'series_rows': sum(row['rows' if cohort == 'ALL' else 'p_rows'] for row in slice_rows),
                'unique_series': len({series for pool in slice_pools for series, p in pool.items()
                                      if cohort == 'ALL' or p == 1}),
                'observed_exits': len(keys), 'exit_months': len({row['signal'] for row in keys}),
                'exit_series': len({row['series'] for row in keys}),
                'exit_no_next': sum(row['close_next'] == 0 for row in keys), 'exit_no_end': len(gaps),
                'exit_no_both': sum(row['mark_status'] == 'NEITHER' for row in keys),
                'exit_unknown_marks': sum(row['mark_status'] == 'UNKNOWN' for row in keys),
                'exit_no_end_months': len(concentration), 'exit_no_end_series': len({row['series'] for row in gaps}),
                'top_gap_management_months': '|'.join(f'{month}={concentration[month]}' for month in top),
                'top_five_gap_count': sum(concentration[month] for month in top),
                'return_seen_to_cutoff': sum(bool(row['return_observed_on']) for row in keys),
                'exit_cross_year': sum(row['exit_cross_year'] for row in keys),
                'return_cross_year': sum(row['return_cross_year'] == 1 for row in keys),
                **followup_numbers(followup, 1), **followup_numbers(followup, 3),
                'unknown_exit_screen_rows_all': sum(row['member_unknown_rows'] for row in slice_rows),
                'unknown_p_rows_all': sum(row['p_unknown_rows'] for row in slice_rows),
                'status': 'UNKNOWN' if any(row['status'] == 'UNKNOWN' for row in slice_rows) else 'OK',
            })
    return result


def horizon_coverage(timeline, calendar, pools):
    result = []
    for years in YEARS:
        target = [row for row in timeline if row[f'y{years}'] == '1']
        source_months = [row for row in target if row['month'] in calendar]
        slices = [(row, pools[calendar[row['month']][0]]) for row in source_months
                  if calendar[row['month']][1] is not None]
        p_counts = [(row, len(pool), sum(value == 1 for value in pool.values())) for row, pool in slices]
        p_years = Counter(row['return_month'][:4] for row, _, supports in p_counts if supports)
        result.append({
            'target_years': years, 'target_months': len(target),
            'raw_projection_calendar_months': len(source_months), 'raw_price_months_verified': None,
            'raw_price_months_status': 'UNKNOWN',
            'months_without_raw_projection_calendar': len(target) - len(source_months),
            'months_with_membership_slice': len(slices), 'months_without_membership_slice': len(target) - len(slices),
            'p_rows': sum(supports for _, _, supports in p_counts),
            'months_with_p': sum(supports > 0 for _, _, supports in p_counts),
            'months_all_rows_p': sum(size > 0 and supports == size for _, size, supports in p_counts),
            'management_years_with_p_all_12_months': sum(count == 12 for count in p_years.values()),
            'r102_account_years_run': 0, 'long_account_status': 'STOP',
        })
    return result


def phase_numbers(exits):
    returns = [row for row in exits if row['return_observed_on']]
    late = [row['months_absent_before_return'] for row in returns if row['months_absent_before_return'] > 0]
    return {
        'return_observed': len(returns), 'return_same_month_end': len(returns) - len(late),
        'return_positive_months_min': min(late, default=None), 'return_positive_months_max': max(late, default=None),
        'return_unknown': len(exits) - len(returns), 'open_claim_book_status': 'UNKNOWN',
        'position_status': 'UNKNOWN', 'settlement_status': 'UNKNOWN', 'spendability_status': 'UNKNOWN',
        'market_path': 'STOP',
    }


def calculate(root):
    versions = check_versions(root)
    timeline = list(read_csv(root / TIMELINE))
    targets = {}
    for years in YEARS:
        pairs = [(row['month'], row['return_month']) for row in timeline if row[f'y{years}'] == '1']
        start = f'{2021 - years}-12'
        expected = [(shift_month(start, i), shift_month(start, i + 1)) for i in range(12 * years)]
        if pairs != expected:
            raise InputError(f'INVALID_TIMELINE {years}')
        targets[years] = pairs
    target = targets[25]
    reference = root / R102 / 'reference'
    months, exits, requests, calendar, pools = build_registry(
        target, read_csv(reference / 'calendar.csv'), read_csv(reference / 'series.csv.gz'),
        read_csv(reference / 'after.csv.gz'),
    )
    if sum(row['month'] <= '1999-12' for row in months) != 37:
        raise InputError('INVALID_EARLY_SLICE')
    coverage = group_coverage(months, exits, requests, pools)
    horizons = horizon_coverage(timeline, calendar, pools)
    examples, detail = teaching_examples()
    summary = {
        'base_revision': BASE, 'input_sha256': versions,
        'status': 'UNKNOWN' if any(row['status'] == 'UNKNOWN' for row in months) else 'OK',
        'scope': {'start_signal_month': target[0][0], 'last_signal_month': target[-1][0],
                  'last_observed_session': calendar['2021-12'][0], 'followup_anchor': 'FIRST_MONTH_END_WITHOUT_SPELL'},
        'exits': phase_numbers(exits), 'coverage_all_y25': coverage[0], 'coverage_p_y25': coverage[1],
        'horizons': horizons,
        'teaching_example_at_2021_01_05_micro': {
            row['scenario']: {key: row[key] for key in MONETARY_FIELDS}
            for row in examples if row['as_of'] == '2021-01-05'
        },
    }
    tables = {'months': months, 'exits': exits, 'document_queue': requests, 'coverage': coverage,
              'horizons': horizons, 'example': examples}
    return summary, tables, detail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        summary, tables, detail = calculate(args.root)
    except (OSError, ValueError, KeyError) as error:
        write_json(args.out / 'summary.json', {'status': 'STOP', 'reason': str(error), 'base_revision': BASE})
        print(f'STOP {error}', file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.out / f'{name}.csv', rows)
    write_json(args.out / 'summary.json', summary)
    write_json(args.out / 'example.json', detail)
    from section import render
    (args.out / 'section.md').write_text(render(summary, tables), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
