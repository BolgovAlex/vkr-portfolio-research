"""Концентрация архивных пропусков и границы по опубликованным агрегатам."""

from collections import defaultdict
from datetime import date
from fractions import Fraction


COUNTS = ('missing', 'exit_missing', 'next_missing', 'no_later', 'prior_gaps', 'source_change', 'lag_sum')
BANDS = {'1': (1, 1), '2-5': (2, 5), '6-10': (6, 10), '>10': (11, None)}


def count_fields(row, fields):
    counts = {}
    for key in fields:
        text = row[key]
        if text == '':
            raise ValueError(f'UNKNOWN ARCHIVE_FIELD {key}')
        if not text.isascii() or not text.isdecimal():
            raise ValueError(f'STOP INVALID_ARCHIVE_COUNT {key} {text!r}')
        counts[key] = int(text)
    return counts


def check_counts(row):
    if (any(row[key] > row['missing'] for key in COUNTS[1:-1]) or row['no_later'] > row['next_missing']
            or row['lag_sum'] < row['missing'] or (not row['missing'] and row['lag_sum'])):
        raise ValueError('STOP INCONSISTENT_GAP_COUNTS')


def sum_counts(rows):
    return {key: sum(row[key] for row in rows) for key in COUNTS}


def local_overlap(row):
    """Точные границы пересечения выхода и отсутствия поздней отметки при данных полях."""
    population, exits, no_later = (row[key] for key in ('missing', 'exit_missing', 'no_later'))
    return max(0, exits + no_later - population), min(exits, no_later)


def partition_overlap(rows):
    ranges = [local_overlap(row) for row in rows]
    return sum(lo for lo, _ in ranges), sum(hi for _, hi in ranges)


def witness(counts, joint):
    """Таблица 2 × 2 для выбранного допустимого конца границы."""
    n, exits, no_later = (counts[key] for key in ('missing', 'exit_missing', 'no_later'))
    lo, hi = local_overlap(counts)
    if not lo <= joint <= hi:
        raise ValueError('STOP INFEASIBLE_OVERLAP_WITNESS')
    return {'exit_no_later': joint, 'exit_later': exits - joint, 'continued_no_later': no_later - joint,
            'continued_later': n - exits - no_later + joint}


def month_counts(gaps):
    result = []
    seen_signals = set()
    for row in gaps:
        signal, month = row['signal'], row['return_month']
        try:
            parsed = date.fromisoformat(signal)
        except ValueError as error:
            raise ValueError(f'STOP INVALID_SIGNAL {signal!r}') from error
        if parsed.isoformat() != signal or signal in seen_signals:
            raise ValueError(f'STOP INVALID_OR_DUPLICATE_SIGNAL {signal!r}')
        seen_signals.add(signal)
        year, zero_month = divmod(parsed.year * 12 + parsed.month, 12)
        if month != f'{year:04d}-{zero_month + 1:02d}':
            raise ValueError(f'STOP WRONG_MANAGEMENT_MONTH {signal} {month}')
        counts = count_fields(row, ('h60', *COUNTS))
        check_counts(counts)
        if counts['h60'] < counts['missing']:
            raise ValueError(f'STOP GAPS_EXCEED_H60 {month}')
        result.append({'signal': signal, 'month': month, **counts})
    return result


def lag_counts(lags):
    bands = {}
    for row in lags:
        label, band = row['exit'], row['lag_sessions']
        if label not in ('0', '1') or band not in BANDS or (label, band) in bands:
            raise ValueError(f'STOP INVALID_OR_DUPLICATE_LAG_GROUP {label} {band}')
        counts = count_fields(row, COUNTS)
        check_counts(counts)
        lo, hi = BANDS[band]
        n, days = counts['missing'], counts['lag_sum']
        if (counts['exit_missing'] != int(label) * n or days < lo * n
                or (hi is not None and days > hi * n)):
            raise ValueError(f'STOP INCONSISTENT_LAG_GROUP {label} {band}')
        bands[label, band] = {
            'exit': int(label), 'lag_sessions': band, **counts,
            'has_later_mark': n - counts['no_later'],
        }
    if set(bands) != {(label, band) for label in ('0', '1') for band in BANDS}:
        raise ValueError('STOP INCOMPLETE_LAG_GROUPS')
    return [bands[label, band] for label in ('0', '1') for band in BANDS]


def archive_study(gaps, lags):
    months = month_counts(gaps)
    lag_rows = lag_counts(lags)
    total = sum_counts(months)
    if total != sum_counts(lag_rows):
        raise ValueError('STOP ARCHIVE_AGGREGATE_MISMATCH')
    joint = sum(row['no_later'] for row in lag_rows if row['exit'])
    next_joint = sum(row['next_missing'] for row in lag_rows if row['exit'])
    year_groups = defaultdict(list)
    for row in months:
        year_groups[row['month'][:4]].append(row)
    year_counts = [sum_counts(rows) for rows in year_groups.values()]
    month_lo, month_hi = partition_overlap(months)
    if not month_lo <= joint <= month_hi:
        raise ValueError('STOP LAG_OVERLAP_OUTSIDE_MONTH_MARGINS')

    years = []
    for year, rows in year_groups.items():
        counts = sum_counts(rows)
        lo, hi = partition_overlap(rows)
        joint_lo = max(lo, joint - (month_hi - hi))
        joint_hi = min(hi, joint - (month_lo - lo))
        h60 = sum(row['h60'] for row in rows)
        years.append({
            'management_year': year, 'months': len(rows), 'h60': h60, **counts,
            'months_with_gap': sum(row['missing'] > 0 for row in rows),
            'has_later_mark': counts['missing'] - counts['no_later'],
            'continued_membership': counts['missing'] - counts['exit_missing'],
            'exit_no_later_lower': joint_lo, 'exit_no_later_upper': joint_hi,
            'exit_later_lower': counts['exit_missing'] - joint_hi,
            'exit_later_upper': counts['exit_missing'] - joint_lo,
            'missing_per_10000_h60': round(10_000 * Fraction(counts['missing'], h60), 4) if h60 else None,
            'legal_entitlement_status': 'UNKNOWN',
        })
    ranked = sorted(years, key=lambda row: (-row['missing'], row['management_year']))
    bounds = []
    for level, (lo, hi) in (
        ('POOLED_MARGINS', local_overlap(total)), ('YEAR_MARGINS', partition_overlap(year_counts)),
        ('MONTH_MARGINS', (month_lo, month_hi)), ('MONTH_MARGINS_AND_LAG_TABLE', (joint, joint)),
    ):
        for endpoint, value in (('LOWER', lo), ('UPPER', hi)):
            bounds.append({'information': level, 'endpoint': endpoint, **witness(total, value)})
    phases = witness(total, joint)
    rights_bounds = [
        {'scope': scope, 'observed_gaps': upper, 'conditional_min_replacements': 0,
         'conditional_max_replacements': upper, 'actual_replacements': 'UNKNOWN', 'nominal_micro': None}
        for scope, upper in (('ALL_EXIT_GAPS', total['exit_missing']), ('EXIT_NO_LATER', phases['exit_no_later']),
                             ('EXIT_LATER_MARK', phases['exit_later']))
    ]
    covered_h60 = sum(row['h60'] for row in months)
    peak_rate = max((row for row in years if row['h60']),
                    key=lambda row: Fraction(row['missing'], row['h60']), default=None)
    summary = {
        'months': len(months), 'years': len(years), 'h60': covered_h60, 'months_with_gap': sum(
            row['missing'] > 0 for row in months), **total,
        'phase_and_exit': phases, 'exit_next_missing': next_joint,
        'exact_first_session_absence_equals_no_later': total['next_missing'] == total['no_later'],
        'long_lags': sum(row['missing'] for row in lag_rows if row['lag_sessions'] == '>10'),
        'long_lags_with_later_mark': sum(row['has_later_mark'] for row in lag_rows if row['lag_sessions'] == '>10'),
        'top_five_year_gap_count': sum(row['missing'] for row in ranked[:5]),
        'top_five_management_years': [row['management_year'] for row in ranked[:5]],
        'peak_rate_management_year': peak_rate['management_year'] if peak_rate else None,
        'actual_held_positions': 'UNKNOWN', 'exit_payment_and_spendability': 'UNKNOWN',
        'pricing_missing_rights': 'UNKNOWN', 'archive_account': 'STOP',
    }
    # CSV сохраняет десятичное значение с явно ограниченной точностью
    for row in years:
        rate = row['missing_per_10000_h60']
        row['missing_per_10000_h60'] = f'{float(rate):.4f}' if rate is not None else None
    return summary, years, lag_rows, bounds, rights_bounds


def horizons(summary):
    result = []
    observed = summary['months']
    for years in (25, 35, 40, 50):
        months = 12 * years
        full = months == observed
        result.append({'target_years': years, 'target_months': months, 'r104_months_screened': observed,
                       'months_outside_r104_projection': months - observed, 'h60_rows_for_target': summary['h60'] if full else None,
                       'missing_closes_for_target': summary['missing'] if full else None,
                       'target_coverage_status': 'MEASURED_MASKS' if full else 'UNKNOWN',
                       'r104_market_account_years': 0, 'market_account_status': 'STOP'})
    return result
