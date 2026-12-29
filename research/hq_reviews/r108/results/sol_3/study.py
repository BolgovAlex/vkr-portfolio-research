"""Сборка переходов, причин отсутствия положительного PRC и границ корзин."""

from collections import defaultdict
from datetime import date

from flows import FULL_FIELDS, PRICE_CELLS, blank_bounds, classify_full, holdings_witness, overlap_bounds


WINDOWS = (25, 35, 40, 50)
BASKETS = (8, 16, 50, 100)
BASE_COUNTS = ('n', 'positive', 'negative', 'zero', 'blank', 'full')
CHANGE_COUNTS = ('kept', 'swap', 'absent', 'unknown_code', 'excluded', 'entered', 'off_positive', 'kept_positive')
EXTRA_COUNTS = ('full_off_candidates', 'full_off_no_positive', 'full_not_kept', 'new_full', 'base_off_candidates',
                'unknown_code_positive_lower', 'unknown_code_positive_upper', 'broken_blank_lower',
                'broken_blank_upper', 'off_row_blank_lower', 'off_row_blank_upper',
                'no_row_or_blank_lower', 'no_row_or_blank_upper')
PEAK_FIELDS = ('full_not_kept', 'full_off_candidates', 'base_off_candidates', 'new_full', 'entered',
               'full_no_positive', 'full_exit_positive')


def shift(month, by=1):
    year, number = map(int, month.split('-'))
    year, index = divmod(year * 12 + number - 1 + by, 12)
    return f'{year:04d}-{index + 1:02d}'


def count(row, key):
    value = row[key]
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f'STOP INVALID_COUNT {key}')
    return int(value)


def month_from_date(signal):
    try:
        canonical = date.fromisoformat(signal).isoformat()
    except (TypeError, ValueError) as error:
        raise ValueError('STOP INVALID_SIGNAL_DATE') from error
    if canonical != signal:
        raise ValueError('STOP INVALID_SIGNAL_DATE')
    return shift(signal[:7])


def month_axis(rows):
    expected = [shift('1972-01', i) for i in range(600)]
    allowed = set(expected)
    got = {}
    previous = ''
    for row in rows:
        month, signal = row['return_month'], row['signal']
        if month not in allowed or month_from_date(signal) != month:
            raise ValueError('STOP OUTSIDE_R108_MONTH_AXIS')
        if month <= previous:
            raise ValueError('STOP DUPLICATE_OR_UNORDERED_MONTH')
        if row['status'] not in ('OK', 'UNKNOWN'):
            raise ValueError('STOP INVALID_MONTH_STATUS')
        values = {key: count(row, key) for key in BASE_COUNTS}
        known = row['status'] == 'OK' and None not in values.values()
        if known and (sum(values[key] for key in ('positive', 'negative', 'zero', 'blank')) != values['n']
                      or not 0 <= values['full'] <= values['positive'] <= values['n']):
            raise ValueError(f'STOP MONTH_PRICE_PARTITION {month}')
        got[month] = {'return_month': month, 'signal': signal, 'status': 'OK' if known else 'UNKNOWN', **values}
        previous = month
    return [got.get(month, {'return_month': month, 'signal': None, 'status': 'UNKNOWN', **dict.fromkeys(BASE_COUNTS)})
            for month in expected]


def reconciled_pair(first, second, values):
    cells = classify_full(first['full'], {key: values[key] for key in FULL_FIELDS})
    base_off = values['absent'] + values['unknown_code'] + values['excluded']
    full_off = values['full_absent'] + values['full_unknown'] + values['full_excluded']
    full_next_kept_in_n = values['full_kept'] + values['full_broken']
    base_kept_full_positive = cells['kept_positive'] + cells['broken_positive']
    old_positive_total = values['kept_positive'] + values['off_positive']
    if (values['kept'] + base_off != first['n'] or values['kept'] + values['entered'] != second['n']
            or values['swap'] > values['kept'] or values['kept_positive'] > values['kept']
            or values['off_positive'] > values['unknown_code'] + values['excluded']
            or values['full_kept'] > second['full'] or full_next_kept_in_n > values['kept']
            or old_positive_total < first['full'] - values['full_no_positive']
            or not 0 <= second['positive'] - values['kept_positive'] <= values['entered']
            or not 0 <= values['kept_positive'] - base_kept_full_positive <= values['kept'] - full_next_kept_in_n):
        raise ValueError(f'STOP CANDIDATE_FLOW_RECONCILIATION {first["return_month"]}')
    outside_nonfull_with_row = (values['unknown_code'] - values['full_unknown']
                                + values['excluded'] - values['full_excluded'])
    if (values['full_absent'] > values['absent'] or values['full_unknown'] > values['unknown_code']
            or values['full_excluded'] > values['excluded']
            or not 0 <= values['off_positive'] - values['full_exit_positive'] <= outside_nonfull_with_row):
        raise ValueError(f'STOP OFF_LIST_FLOW_RECONCILIATION {first["return_month"]}')
    lo, hi = overlap_bounds(values['full_unknown'] + values['full_excluded'],
                            values['full_exit_positive'], values['full_unknown'])
    return {
        **cells, 'full_off_candidates': full_off, 'full_off_no_positive': full_off - values['full_exit_positive'],
        'full_not_kept': first['full'] - values['full_kept'], 'new_full': second['full'] - values['full_kept'],
        'base_off_candidates': base_off, 'unknown_code_positive_lower': lo, 'unknown_code_positive_upper': hi,
        **blank_bounds(cells, second['negative'], second['zero'], second['blank']),
    }


def basket_fields(initial, no_positive, off_no_positive, held, status):
    prefix = f'k{held}_'
    if status != 'OK':
        return {prefix + 'status': status, **dict.fromkeys(prefix + key for key in (
            'no_positive_lower', 'no_positive_upper', 'off_no_positive_lower', 'off_no_positive_upper'))}
    if held > initial:
        return basket_fields(initial, no_positive, off_no_positive, held, 'UNKNOWN')
    lo, hi = overlap_bounds(initial, no_positive, held)
    off_lo, off_hi = overlap_bounds(initial, off_no_positive, held)
    return {prefix + 'status': 'OK', prefix + 'no_positive_lower': lo, prefix + 'no_positive_upper': hi,
            prefix + 'off_no_positive_lower': off_lo, prefix + 'off_no_positive_upper': off_hi}


def make_flows(months, changes):
    eligible_months = {m['return_month']: m for m in months}
    lookup = {}
    previous = ''
    for change in changes:
        month, next_month = (month_from_date(change[key]) for key in ('signal', 'next_signal'))
        if (month not in eligible_months or next_month not in eligible_months or shift(month) != next_month
                or month <= previous):
            raise ValueError('STOP INVALID_PAIR_CALENDAR')
        for month_key, signal_key in ((month, 'signal'), (next_month, 'next_signal')):
            signal = eligible_months[month_key]['signal']
            if signal is not None and signal != change[signal_key]:
                raise ValueError('STOP PAIR_SIGNAL_MISMATCH')
        lookup[month] = change
        previous = month
    flows = []
    for first, second in zip(months, [*months[1:], None]):
        change = lookup.get(first['return_month'])
        values = {key: count(change, key) for key in (*CHANGE_COUNTS, *FULL_FIELDS)} if change else dict.fromkeys(
            (*CHANGE_COUNTS, *FULL_FIELDS))
        known = second is not None and first['status'] == second['status'] == 'OK' and None not in values.values()
        status = 'OK' if known else 'UNKNOWN' if second is not None else 'OUTSIDE_DECISION_WINDOW'
        details = reconciled_pair(first, second, values) if known else dict.fromkeys((*PRICE_CELLS, *EXTRA_COUNTS))
        if not known:
            values = dict.fromkeys(values)
        reported = {f'base_{key}' if key in ('kept_positive', 'off_positive') else key: value
                    for key, value in values.items()}
        row = {'return_month': first['return_month'], 'signal': first['signal'],
               'next_return_month': second['return_month'] if second else None, 'next_signal': second['signal'] if second else None,
               'status': status, 'initial_full': first['full'] if first['status'] == 'OK' else None,
               'next_full': second['full'] if second and second['status'] == 'OK' else None,
               'next_negative': second['negative'] if second and second['status'] == 'OK' else None,
               'next_zero': second['zero'] if second and second['status'] == 'OK' else None,
               'next_blank': second['blank'] if second and second['status'] == 'OK' else None,
               'year_crossing': int(first['return_month'][:4] != second['return_month'][:4]) if second else None,
               **reported, **details}
        for held in BASKETS:
            row.update(basket_fields(row['initial_full'], row['full_no_positive'], row['full_off_no_positive'], held, status))
        flows.append(row)
    return flows


def total(rows, key):
    values = [row[key] for row in rows]
    return None if None in values else sum(values)


def ratio(numerator, denominator):
    if numerator is None or denominator is None or denominator == 0:
        return None
    return f'{100 * numerator / denominator:.6f}'


def pair_totals(pairs):
    return {'transitions': len(pairs), **{key: total(pairs, key) for key in ('initial_full', *FULL_FIELDS)}}


def details_totals(pairs):
    base = pair_totals(pairs)
    known = [row for row in pairs if row['status'] == 'OK']
    denom = total(known, 'initial_full')
    extra = {key: total(known, key) for key in (*PRICE_CELLS, *EXTRA_COUNTS, 'entered')}
    return {**base, 'measured_transitions': len(known), 'unknown_transitions': len(pairs) - len(known),
            'measured_initial_full': denom, **extra,
            'no_positive_rate_pct': ratio(total(known, 'full_no_positive'), denom),
            'exit_positive_rate_pct': ratio(total(known, 'full_exit_positive'), total(known, 'full_off_candidates')),
            'transitions_with_full_gap': sum(row['full_no_positive'] > 0 for row in known),
            'transitions_with_full_off': sum(row['full_off_candidates'] > 0 for row in known),
            'transitions_with_gap_off': sum(row['full_off_no_positive'] > 0 for row in known),
            'transitions_with_positive_off': sum(row['full_exit_positive'] > 0 for row in known),
            'year_crossings': sum(row['year_crossing'] for row in pairs),
            'measured_crossing_gap_rows': sum(row['full_no_positive'] for row in known if row['year_crossing']),
            'actual_sales_liquidations_or_receivables': 'UNKNOWN'}


def summarize_basket(pairs, held):
    prefix = f'k{held}_'
    known = [row for row in pairs if row[prefix + 'status'] == 'OK']
    return {'held': held, 'transitions': len(pairs), 'bounded_transitions': len(known),
            'unknown_transitions': len(pairs) - len(known),
            'no_positive_sum_lower': total(known, prefix + 'no_positive_lower') if known else None,
            'no_positive_sum_upper': total(known, prefix + 'no_positive_upper') if known else None,
            'off_no_positive_sum_lower': total(known, prefix + 'off_no_positive_lower') if known else None,
            'off_no_positive_sum_upper': total(known, prefix + 'off_no_positive_upper') if known else None,
            'positive_gap_possible_pairs': sum(row[prefix + 'no_positive_upper'] > 0 for row in known),
            'positive_gap_forced_pairs': sum(row[prefix + 'no_positive_lower'] > 0 for row in known),
            'zero_gap_guaranteed_pairs': sum(row[prefix + 'no_positive_upper'] == 0 for row in known)}


def window_outputs(flows):
    transitions, details, baskets, peaks = [], [], [], []
    for years in WINDOWS:
        window = flows[-12 * years:]
        permitted = {row['return_month'] for row in window}
        pairs = [row for row in window if row['next_return_month'] in permitted]
        transitions.append({'years': years, **pair_totals(pairs)})
        details.append({'years': years, 'months': len(window),
                        'months_full_known': sum(row['initial_full'] is not None for row in window),
                        'min_full_on_known_months': min((row['initial_full'] for row in window if row['initial_full'] is not None),
                                                        default=None),
                        **details_totals(pairs)})
        baskets.extend({'years': years, **summarize_basket(pairs, held)} for held in BASKETS)
        measured = [row for row in pairs if row['status'] == 'OK']
        for metric in PEAK_FIELDS:
            peak = max((row[metric] for row in measured), default=None)
            peaks.extend({'years': years, 'metric': metric, 'count': peak, 'signal': row['signal'],
                          'next_signal': row['next_signal'], 'return_month': row['return_month'],
                          'next_return_month': row['next_return_month']} for row in measured if row[metric] == peak)
    return transitions, details, baskets, peaks


def year_outputs(flows):
    years = defaultdict(list)
    boundaries = []
    for row in flows:
        if row['next_return_month'] is not None:
            year = row['return_month'][:4]
            years[year].append(row)
            if row['year_crossing']:
                boundaries.append({'source_management_year': year, **{key: row[key] for key in (
                    'return_month', 'next_return_month', 'signal', 'next_signal', 'status', 'initial_full', 'full_kept',
                    'full_not_kept', 'full_off_candidates', 'full_no_positive', 'full_exit_positive', 'new_full', 'entered')}})
    return [{'management_year': year, **details_totals(rows)} for year, rows in years.items()], boundaries


def witnesses(flows):
    peak = max((row for row in flows if row['status'] == 'OK' and row['initial_full'] >= max(BASKETS)),
               key=lambda row: row['full_no_positive'], default=None)
    if peak is None:
        return []
    results = []
    for held in BASKETS:
        lo, hi = overlap_bounds(peak['initial_full'], peak['full_no_positive'], held)
        for endpoint, quantity in (('LOWER', lo), ('UPPER', hi)):
            results.append({'return_month': peak['return_month'], 'next_return_month': peak['next_return_month'],
                            'held': held, 'endpoint': endpoint, 'held_no_positive': quantity,
                            **holdings_witness(peak, held, quantity)})
    return results
