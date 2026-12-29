"""Выходы в опубликованных агрегатах R105 и условные границы требования."""

from collections import defaultdict, deque
from datetime import date


PAIR = ('exit', 'lost_p', 'lost_h', 'kept')
PAIR_FIELDS = (*PAIR, *(f'{key}_no_close' for key in PAIR), 'incoming')


def as_count(row, name):
    value = row[name]
    if value in ('', None):
        raise ValueError(f'UNKNOWN ARCHIVE_COUNT {row["signal"]} {name}')
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f'STOP INVALID_ARCHIVE_COUNT {row["signal"]} {name}')
    return int(value)


def advance_month(month, offset=1):
    year, number = map(int, month.split('-'))
    year, next_number = divmod(year * 12 + number - 1 + offset, 12)
    return f'{year:04d}-{next_number + 1:02d}'


def management_month(signal):
    try:
        parsed = date.fromisoformat(signal)
    except ValueError as error:
        raise ValueError(f'STOP INVALID_ARCHIVE_SIGNAL {signal!r}') from error
    if parsed.isoformat() != signal:
        raise ValueError(f'STOP INVALID_ARCHIVE_SIGNAL {signal!r}')
    return advance_month(signal[:7])


def terminal_overlap(flow, gap, h60, no_close, exits, month):
    if gap['signal'] != flow['signal'] or gap['return_month'] != month:
        raise ValueError('STOP TERMINAL_GAP_DATE_MISMATCH')
    if (as_count(gap, 'h60'), as_count(gap, 'missing')) != (h60, no_close):
        raise ValueError('STOP TERMINAL_GAP_DENOMINATOR_MISMATCH')
    if any(flow[name] != '' for name in PAIR_FIELDS):
        raise ValueError('STOP TERMINAL_ROW_HAS_NEXT_SIGNAL_FIELDS')
    overlap = as_count(gap, 'exit_missing')
    if not max(0, exits + no_close - h60) <= overlap <= min(exits, no_close):
        raise ValueError('STOP TERMINAL_EXIT_GAP_INCONSISTENT')
    return overlap


def pair_overlap(flow, h60, no_close, exits, next_flow):
    counts = {key: as_count(flow, key) for key in PAIR_FIELDS}
    if (sum(counts[key] for key in PAIR) != h60 or counts['exit'] != exits
            or sum(counts[f'{key}_no_close'] for key in PAIR) != no_close
            or any(counts[f'{key}_no_close'] > counts[key] for key in PAIR)
            or counts['kept'] + counts['incoming'] != as_count(next_flow, 'h60')):
        raise ValueError(f'STOP FLOW_PARTITION_MISMATCH {flow["signal"]}')
    return counts['exit_no_close']


def exit_months(flows, terminal_gap):
    # Первые даты вне 25-летнего окна не входят в знаменатели роли
    latest = list(deque(flows, maxlen=300))
    actual = [management_month(row['signal']) for row in latest]
    expected = [advance_month('1997-01', i) for i in range(300)]
    if actual != expected:
        raise ValueError('STOP ARCHIVE_25Y_CALENDAR_MISMATCH')
    result = []
    for i, (flow, month) in enumerate(zip(latest, actual)):
        h60, no_close, exits = (as_count(flow, key) for key in ('h60', 'no_close', 'exits'))
        if max(no_close, exits) > h60:
            raise ValueError(f'STOP ARCHIVE_COUNT_EXCEEDS_POOL {flow["signal"]}')
        has_pair = i < len(latest) - 1
        if has_pair:
            next_signal = latest[i + 1]['signal']
            overlap = pair_overlap(flow, h60, no_close, exits, latest[i + 1])
        else:
            next_signal = ''
            overlap = terminal_overlap(flow, terminal_gap, h60, no_close, exits, month)
        result.append({'signal': flow['signal'], 'management_month': month, 'next_signal': next_signal,
                       'comparison_status': 'ADJACENT' if has_pair else 'OUTSIDE_DECISION_WINDOW',
                       'h60': h60, 'no_close': no_close, 'exits': exits, 'exit_no_close': overlap,
                       'exit_with_close': exits - overlap, 'continued_no_close': no_close - overlap,
                       'paired_exits': exits if has_pair else None, 'paired_exit_no_close': overlap if has_pair else None,
                       'endpoint_source': 'R105_FLOWS' if has_pair else 'R104_GAPS_TERMINAL',
                       'actual_sale_or_claim': 'UNKNOWN'})
    return result


def exit_totals(rows):
    pairs = [row for row in rows if row['comparison_status'] == 'ADJACENT']
    fields = ('h60', 'exits', 'exit_no_close', 'exit_with_close', 'no_close', 'continued_no_close')
    result = {key: sum(row[key] for row in rows) for key in fields}
    return {'months': len(rows), 'adjacent_pairs': len(pairs), **result,
            **{f'paired_{key}': sum(row[key] for row in pairs) if pairs else None
               for key in ('h60', 'no_close', 'exits', 'exit_no_close', 'exit_with_close')},
            'exit_months': sum(row['exits'] > 0 for row in rows),
            'exit_missing_months': sum(row['exit_no_close'] > 0 for row in rows)}


def summarize_archive(flows, terminal_gap):
    months = exit_months(flows, terminal_gap)
    calendar_years = defaultdict(list)
    for row in months:
        calendar_years[row['management_month'][:4]].append(row)
    years = [{'management_year': year, **exit_totals(rows)} for year, rows in calendar_years.items()]
    boundary = [
        {'scope': 'ADJACENT_PAIRS', **exit_totals(months[:-1])},
        {'scope': 'TERMINAL_MONTH', **exit_totals(months[-1:])},
        {'scope': 'ALL_25Y_MONTH_OUTCOMES', **exit_totals(months)},
    ]
    full = boundary[-1]
    if (full['h60'], full['no_close']) != (113_429, 284):
        raise ValueError('STOP ARCHIVE_DENOMINATOR_MISMATCH')
    summary = {'status': 'AGGREGATE_DIAGNOSTIC', 'archive_account': 'STOP',
               'legal_exit_terms_or_amount': 'UNKNOWN', 'confirmation_timing': 'UNKNOWN',
               'proven_market_account_years': 0, 'target_horizons_outside_role_comparison': [35, 40, 50],
               'boundary': boundary, 'terminal_month': months[-1]}
    return summary, months, years, boundary


def conditional_bounds(quantity, unit_low, unit_high, opening, earliest, latest):
    """Границы при известном остатке и условно признанном денежном праве."""
    required = {'quantity': quantity, 'unit_low': unit_low, 'opening': opening}
    optional = {'unit_high': unit_high, 'earliest': earliest, 'latest': latest}
    for key, value in required.items():
        if value is None:
            raise ValueError(f'UNKNOWN {key}')
    for key, value in {**required, **optional}.items():
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError(f'STOP INVALID_BOUND {key}')
    if unit_high is not None and unit_high < unit_low:
        raise ValueError('STOP INVERTED_UNIT_BOUNDS')
    if earliest is not None and latest is not None and latest < earliest:
        raise ValueError('STOP INVERTED_CONFIRMATION_BOUNDS')
    nominal_low = quantity * unit_low
    nominal_high = None if quantity and unit_high is None else quantity * (unit_high or 0)
    possibly_paid = earliest is None or opening >= earliest
    certainly_paid = latest is not None and opening >= latest
    return {'nominal_lower_micro': nominal_low, 'nominal_upper_micro': nominal_high,
            'available_lower_micro': nominal_low if certainly_paid else 0,
            'available_upper_micro': nominal_high if possibly_paid else 0,
            'pending_lower_micro': 0 if possibly_paid else nominal_low,
            'pending_upper_micro': 0 if certainly_paid else nominal_high}


def bounds_examples():
    return [dict(case=name, quantity=q, unit_lower_micro=lo, unit_upper_micro=hi,
                 opening=at, earliest_confirmation=first, latest_confirmation=last,
                 **conditional_bounds(q, lo, hi, at, first, last), status='CONDITIONAL_ONLY')
            for name, q, lo, hi, at, first, last in (
                ('ZERO_POSITION', 0, 0, None, 1, None, None),
                ('UNKNOWN_UNIT_AND_CONFIRMATION', 40, 0, None, 1, None, None),
                ('BEFORE_CONFIRMATION_INTERVAL', 40, 50_000, 150_000, 1, 2, 4),
                ('INSIDE_CONFIRMATION_INTERVAL', 40, 50_000, 150_000, 3, 2, 4),
                ('AFTER_CONFIRMATION_INTERVAL', 40, 50_000, 150_000, 4, 2, 4),
            )]
