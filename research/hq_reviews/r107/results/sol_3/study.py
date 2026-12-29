"""Календарь, сверка опубликованных агрегатов и сводки R107."""

from collections import defaultdict
from datetime import date

from turnover import DEPTHS, difference, entry_counts, sum_known, validate_pair


WINDOWS = (25, 35, 40, 50)
COUNTS = (*(f'n{depth}' for depth in DEPTHS), 'new_seen', 'back')
CHANGES = (*(f'lost{depth}' for depth in DEPTHS), 'retained', 'arrivals')


def shift(month, offset=1):
    year, number = map(int, month.split('-'))
    year, index = divmod(year * 12 + number - 1 + offset, 12)
    return f'{year:04d}-{index + 1:02d}'


def approved_months():
    return {shift('1971-12', i).replace('-', ''): shift('1971-12', i + 1) for i in range(600)}


def count(row, key):
    value = row[key]
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f'STOP INVALID_AGGREGATE_COUNT {key}')
    return int(value)


def index_approved(rows, permitted):
    result = {}
    prior = ''
    for row in rows:
        key = row['ym']
        if key not in permitted:
            raise ValueError('STOP MONTH_OUTSIDE_APPROVED_AXIS')
        if key <= prior:
            raise ValueError('STOP DUPLICATE_OR_UNORDERED_MONTH')
        result[key] = row
        prior = key
    return result


def breadth_axis(rows):
    axis = approved_months()
    supplied = index_approved(rows, axis)
    result = []
    for ym, month in axis.items():
        row = supplied.get(ym)
        if row is None:
            result.append({'ym': ym, 'signal': None, 'return_month': month,
                           **dict.fromkeys(COUNTS), 'row_status': 'UNKNOWN'})
            continue
        signal = row['signal']
        try:
            canonical = date.fromisoformat(signal).isoformat()
        except (TypeError, ValueError) as error:
            raise ValueError('STOP INVALID_BREADTH_SIGNAL') from error
        if (canonical != signal or signal[:7].replace('-', '') != ym
                or row['return_month'] != month):
            raise ValueError('STOP BREADTH_CALENDAR_MISMATCH')
        values = {key: count(row, key) for key in COUNTS}
        known_depths = [values[f'n{k}'] for k in DEPTHS if values[f'n{k}'] is not None]
        if known_depths != sorted(known_depths, reverse=True):
            raise ValueError('STOP NON_NESTED_DEPTHS')
        entries = sum_known(values['new_seen'], values['back'])
        if entries is not None and values['n1'] is not None and entries > values['n1']:
            raise ValueError('STOP ENTRANTS_EXCEED_CURRENT_STATE')
        result.append({'ym': ym, 'signal': signal, 'return_month': month, **values,
                       'row_status': 'UNKNOWN' if None in values.values() else 'OK'})
    return result


def make_flows(breadth, changes):
    claims = index_approved(changes, {row['ym'] for row in breadth[:-1]})
    result = []
    for a, b in zip(breadth, [*breadth[1:], None]):
        change = claims.get(a['ym'])
        has_both_months = a['signal'] is not None and b is not None and b['signal'] is not None
        values = {key: count(change, key) for key in CHANGES} if has_both_months and change else dict.fromkeys(CHANGES)
        first = b['new_seen'] if has_both_months else None
        back = b['back'] if has_both_months else None
        if b is None:
            status = 'OUTSIDE_DECISION_WINDOW'
        else:
            try:
                status = validate_pair({k: a[f'n{k}'] for k in DEPTHS}, {k: b[f'n{k}'] for k in DEPTHS},
                                       values, first, back)
            except ValueError as error:
                raise ValueError(f'{error} at {a["ym"]}') from error
        result.append({
            'ym': a['ym'], 'signal': a['signal'], 'return_month': a['return_month'],
            'next_ym': b['ym'] if b else None, 'next_signal': b['signal'] if b else None,
            'next_return_month': b['return_month'] if b else None,
            'status': status, **{f'n{k}': a[f'n{k}'] for k in DEPTHS},
            **values, 'next_first_seen_in_panel': first, 'next_returned_in_panel': back,
            'management_year_crossing': int(a['return_month'][:4] != b['return_month'][:4]) if b else None,
            'signal_year_crossing': int(a['ym'][:4] != b['ym'][:4]) if b else None,
        })
    return result


def total(rows, field):
    return sum_known(*(row[field] for row in rows))


def report_turnover(rows):
    return [dict(depth=depth, pairs=len(rows), at_start=total(rows, f'n{depth}'), lost=total(rows, f'lost{depth}'))
            for depth in DEPTHS]


def percent(numerator, denominator):
    if numerator is None or denominator is None or denominator == 0:
        return None
    return f'{100 * numerator / denominator:.6f}'


def window_control(rows):
    result = {}
    prior = 0
    for row in rows:
        years = count(row, 'years')
        if years not in WINDOWS or years <= prior:
            raise ValueError('STOP INVALID_OR_UNORDERED_WINDOW')
        result[years] = {key: count(row, key) for key in ('unique_ids', 'always', 'first', 'last', 'both_ends')}
        prior = years
    return result


def check_endpoints(first, last, control):
    for label, observed in (('first', first), ('last', last)):
        expected = control[label]
        if observed is not None and expected is not None and observed != expected:
            raise ValueError(f'STOP WINDOW_ENDPOINT_MISMATCH {label}')
    unique, both, always = (control[key] for key in ('unique_ids', 'both_ends', 'always'))
    limits = ((both, first), (both, last), (always, both), (first, unique), (last, unique),
              (difference(sum_known(first, last), both), unique))
    if any(a is not None and b is not None and a > b for a, b in limits):
        raise ValueError('STOP INCONSISTENT_WINDOW_ENDPOINTS')


def summarize_window(part, pairs, control):
    first, last = part[0], part[-1]
    check_endpoints(first['n1'], last['n1'], control)
    arrivals, new_seen, back = (total(pairs, key) for key in ('arrivals', 'next_first_seen_in_panel', 'next_returned_in_panel'))
    lost = total(pairs, 'lost1')
    net = difference(arrivals, lost)
    actual_net = difference(last['n1'], first['n1'])
    if net is not None and actual_net is not None and net != actual_net:
        raise ValueError('STOP WINDOW_NET_FLOW_MISMATCH')
    cross = [row for row in pairs if row['management_year_crossing']]
    entries = entry_counts(first['n1'], arrivals, control['unique_ids'], new_seen, back)
    return {'first_ym': first['ym'], 'last_ym': last['ym'], 'first_return_month': first['return_month'],
            'last_return_month': last['return_month'], 'months': len(part), 'adjacent_pairs': len(pairs),
            'first_state': first['n1'], 'last_state': last['n1'], 'first_signal_new_seen': first['new_seen'],
            'first_signal_back': first['back'], 'last_signal_new_seen': last['new_seen'], 'last_signal_back': last['back'],
            'unique_keys': control['unique_ids'],
            'present_every_month': control['always'], 'both_endpoints': control['both_ends'],
            'both_endpoints_with_internal_gap': difference(control['both_ends'], control['always']),
            'arrivals': arrivals, 'departures': lost, 'net_change': net,
            'first_seen_in_available_history': new_seen, 'returned_in_available_history': back, **entries,
            'cross_management_year_pairs': len(cross), 'cross_management_year_arrivals': total(cross, 'arrivals'),
            'cross_management_year_new_seen': total(cross, 'next_first_seen_in_panel'),
            'cross_management_year_back': total(cross, 'next_returned_in_panel'),
            'cross_management_year_lost62': total(cross, 'lost62'),
            'status': 'UNKNOWN' if (any(row['status'] != 'OK' for row in pairs) or first['row_status'] != 'OK'
                                    or last['row_status'] != 'OK' or None in control.values()) else 'OK'}


def window_study(breadth, flows, controls):
    lookup = window_control(controls)
    turnover, entries = [], []
    for years in WINDOWS:
        part = breadth[-years * 12:]
        months = {row['ym'] for row in part}
        pairs = [row for row in flows if row['ym'] in months and row['next_ym'] in months]
        control = lookup.get(years, dict.fromkeys(('first', 'last', 'unique_ids', 'always', 'both_ends')))
        turnover.extend({'years': years, **row} for row in report_turnover(pairs))
        entries.append({'years': years, **summarize_window(part, pairs, control)})
    return turnover, entries


def year_study(flows):
    groups = defaultdict(list)
    for row in flows[-300:]:
        if row['next_ym'] is not None:
            groups[row['return_month'][:4]].append(row)
    result = []
    for year, rows in groups.items():
        lost1, lost62, n1, n62 = (total(rows, key) for key in ('lost1', 'lost62', 'n1', 'n62'))
        result.append({'management_year': year, 'pairs': len(rows), 'at_start1': n1, 'lost1': lost1,
                       'at_start62': n62, 'lost62': lost62, 'share_lost62_in_lost1_pct': percent(lost62, lost1),
                       'loss_rate1_pct': percent(lost1, n1), 'loss_rate62_pct': percent(lost62, n62),
                       'pairs_with_long_departures': sum(row['lost62'] > 0 for row in rows) if lost62 is not None else None,
                       'management_year_crossings': sum(row['management_year_crossing'] for row in rows)})
    return result


def boundary_table(flows):
    rows = []
    for row in flows:
        if row['management_year_crossing']:
            rows.append({'source_management_year': row['return_month'][:4],
                         **{key: row[key] for key in ('ym', 'next_ym', 'return_month', 'next_return_month', 'retained',
                                                      'arrivals', 'next_first_seen_in_panel', 'next_returned_in_panel',
                                                      'lost1', 'lost62', 'status')}})
    return rows
