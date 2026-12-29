"""Сборка статистики из публичных численностей R106."""

from collections import defaultdict
from datetime import date
from fractions import Fraction

from flows import arrangement, extra_cells, held_loss_bounds


WINDOWS = (25, 35, 40, 50)
HOLDINGS = (8, 16)
EXTRA_FIELDS = ('extra', 'extra_prior_spell', 'extra_one_source', 'extra_both')
CELL_FIELDS = ('prior_one_source', 'prior_not_one_source',
               'no_known_prior_one_source', 'no_known_prior_not_one_source')
FLOW_FIELDS = ('retained', 'exits', 'lost_p', 'lost_x', 'arrivals')


def shift(month, by=1):
    year, number = map(int, month.split('-'))
    next_year, index = divmod(year * 12 + number - 1 + by, 12)
    return f'{next_year:04d}-{index + 1:02d}'


def count(row, key, *, optional=False):
    value = row[key]
    if value == '' or value is None:
        if optional:
            return None
        raise ValueError(f'UNKNOWN ARCHIVE_COUNT {row["signal"]} {key}')
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f'STOP INVALID_ARCHIVE_COUNT {row["signal"]} {key}')
    return int(value)


def coverage_rows(rows):
    result = []
    for row in rows:
        day = row['signal']
        if date.fromisoformat(day).isoformat() != day or shift(day[:7]) != row['return_month']:
            raise ValueError(f'STOP INVALID_SIGNAL_MONTH {day} {row["return_month"]}')
        values = {key: count(row, key) for key in ('members', 'p', 'mask', 'x60', 'single')}
        p, x60, single = (values[key] for key in ('p', 'x60', 'single'))
        if not 0 <= single <= x60 <= p <= values['members'] or values['mask'] not in (0, 1):
            raise ValueError(f'STOP INCONSISTENT_COVERAGE {day}')
        h60 = count(row, 'h60', optional=True)
        extra = {key: count(row, key, optional=True) for key in EXTRA_FIELDS}
        if h60 is None:
            if any(value is not None for value in extra.values()):
                raise ValueError(f'STOP EXTRA_WITHOUT_H60 {day}')
            cells = dict.fromkeys(CELL_FIELDS)
        else:
            if h60 > x60 or extra['extra'] != x60 - h60:
                raise ValueError(f'STOP EXTRA_DIFF_MISMATCH {day}')
            if any(value is None for value in extra.values()):
                raise ValueError(f'UNKNOWN EXTRA_DECOMPOSITION {day}')
            one = extra['extra_one_source']
            if one > single or extra['extra'] - one > x60 - single:
                raise ValueError(f'STOP SOURCE_MARGIN_MISMATCH {day}')
            try:
                cells = extra_cells(*extra.values())
            except ValueError as error:
                raise ValueError(f'STOP EXTRA_CROSS_TABLE {day} {error}') from error
        result.append({'signal': day, 'return_month': row['return_month'], **values, 'h60': h60, **extra, **cells})
    expected = [shift('1972-01', i) for i in range(600)]
    if [row['return_month'] for row in result] != expected:
        raise ValueError('STOP R106_CALENDAR_MISMATCH')
    return result


def bound_fields(population, losses, exits, held):
    if population is None:
        lower, upper, exit_lower, exit_upper = (None,) * 4
        status = 'OUTSIDE_DECISION_WINDOW'
    elif held > population:
        lower, upper, exit_lower, exit_upper = (None,) * 4
        status = 'UNKNOWN'
    else:
        lower, upper = held_loss_bounds(population, losses, held)
        exit_lower, exit_upper = held_loss_bounds(population, exits, held)
        status = 'OK'
    return {f'k{held}_status': status, f'k{held}_leaving_lower': lower, f'k{held}_leaving_upper': upper,
            f'k{held}_exits_lower': exit_lower, f'k{held}_exits_upper': exit_upper}


def transition_rows(coverage, transitions):
    lookup = {}
    for row in transitions:
        key = row['signal'], row['next_signal']
        if key in lookup:
            raise ValueError(f'STOP DUPLICATE_TRANSITION {key[0]} {key[1]}')
        lookup[key] = row
    expected = {(a['signal'], b['signal']) for a, b in zip(coverage, coverage[1:])}
    if lookup.keys() != expected:
        raise ValueError('STOP TRANSITION_KEYS_MISMATCH')
    result = []
    for first, second in zip(coverage, [*coverage[1:], None]):
        n = first['x60']
        if second is None:
            values = dict.fromkeys(FLOW_FIELDS)
            losses = None
        else:
            row = lookup[first['signal'], second['signal']]
            values = {key: count(row, key) for key in FLOW_FIELDS}
            losses = values['exits'] + values['lost_p'] + values['lost_x']
            if n != values['retained'] + losses or second['x60'] != values['retained'] + values['arrivals']:
                raise ValueError(f'STOP X60_FLOW_RECONCILIATION {first["signal"]} {second["signal"]}')
        entry = {
            'signal': first['signal'], 'return_month': first['return_month'], 'x60': n,
            'next_signal': second['signal'] if second else None, 'next_return_month': second['return_month'] if second else None,
            'next_x60': second['x60'] if second else None, 'mask': first['mask'],
            'next_mask': second['mask'] if second else None,
            'both_mask': int(first['mask'] == second['mask'] == 1) if second else None,
            'status': 'OK' if second else 'OUTSIDE_DECISION_WINDOW', **values, 'leaving': losses,
            'loss_rate_pct': percent(losses, n) if second else None,
        }
        for held in HOLDINGS:
            entry.update(bound_fields(n if second else None, losses, values['exits'], held))
        result.append(entry)
    return result


def percent(numerator, denominator):
    return f'{100 * numerator / denominator:.6f}' if denominator else None


def summarize_pairs(pairs):
    total = sum(row['leaving'] for row in pairs)
    start_total = sum(row['x60'] for row in pairs)
    peak = max(pairs, key=lambda row: row['leaving'], default=None)
    peak_exit = max(pairs, key=lambda row: row['exits'], default=None)
    rate_peak = max((row for row in pairs if row['x60']),
                    key=lambda row: Fraction(row['leaving'], row['x60']), default=None)
    return {
        'transitions': len(pairs), 'transitions_with_positive_x60': sum(row['x60'] > 0 for row in pairs),
        'departures_total': total, 'start_x60_rows': start_total, 'departure_rate_pct': percent(total, start_total),
        **{key: sum(row[key] for row in pairs) for key in FLOW_FIELDS},
        'exit_rate_pct': percent(sum(row['exits'] for row in pairs), start_total),
        'zero_departure_transitions': sum(row['leaving'] == 0 for row in pairs),
        'zero_membership_exit_transitions': sum(row['exits'] == 0 for row in pairs),
        'peak_departures': peak['leaving'] if peak else None,
        'first_peak_departures_return_month': peak['return_month'] if peak else None,
        'peak_departures_ties': sum(row['leaving'] == peak['leaving'] for row in pairs) if peak else 0,
        'peak_membership_exits': peak_exit['exits'] if peak_exit else None,
        'first_peak_exit_return_month': peak_exit['return_month'] if peak_exit else None,
        'peak_rate_pct': rate_peak['loss_rate_pct'] if rate_peak else None,
        'first_peak_rate_return_month': rate_peak['return_month'] if rate_peak else None,
        'cross_year_transitions': sum(row['return_month'][:4] != row['next_return_month'][:4] for row in pairs),
    }


def summarize_bounds(pairs, held):
    key = f'k{held}_'
    measured = [row for row in pairs if row[key + 'status'] == 'OK']
    result = {
        'held_in_start_x60': held, 'transitions': len(pairs), 'measured_transitions': len(measured),
        'unknown_transitions_start_too_small': len(pairs) - len(measured),
    }
    for cause in ('leaving', 'exits'):
        lower = [row[key + cause + '_lower'] for row in measured]
        upper = [row[key + cause + '_upper'] for row in measured]
        result.update({
            f'{cause}_sum_lower': sum(lower) if measured else None,
            f'{cause}_sum_upper': sum(upper) if measured else None,
            f'{cause}_guaranteed_zero_pairs': sum(value == 0 for value in upper),
            f'{cause}_positive_possible_pairs': sum(value > 0 for value in upper),
            f'{cause}_positive_forced_pairs': sum(value > 0 for value in lower),
        })
    return result


def summarize_extra(rows):
    comparable = [row for row in rows if row['h60'] is not None]
    no_h60 = [row for row in rows if row['h60'] is None]
    summary = {
        'months': len(rows), 'months_with_positive_x60': sum(row['x60'] > 0 for row in rows),
        'months_x60_ge8': sum(row['x60'] >= 8 for row in rows), 'months_x60_ge16': sum(row['x60'] >= 16 for row in rows),
        'months_h60_known': len(comparable), 'months_h60_unknown': len(no_h60),
        'members_rows': sum(row['members'] for row in rows), 'p_rows': sum(row['p'] for row in rows),
        'x60_rows': sum(row['x60'] for row in rows), 'x60_on_h60_unknown_months': sum(row['x60'] for row in no_h60),
        'h60_on_comparable_months': sum(row['h60'] for row in comparable) if comparable else None,
        **{key: sum(row[key] for row in comparable) if comparable else None for key in (*EXTRA_FIELDS, *CELL_FIELDS)},
        'actual_unsettled_claims': 'UNKNOWN', 'actual_amounts': 'UNKNOWN',
    }
    return summary


def selected_pairs(flows, coverage):
    signals = {row['signal'] for row in coverage}
    return [row for row in flows if row['signal'] in signals and row['next_signal'] in signals]


def window_tables(coverage, flows):
    horizons, bounds, extras = [], [], []
    for years in WINDOWS:
        window = coverage[-12 * years:]
        for scope, rows in (('ALL', window), ('FULL_MASK', [row for row in window if row['mask']])):
            label = {'years': years, 'scope': scope}
            pairs = selected_pairs(flows, rows)
            horizons.append({**label, 'target_months': 12 * years, 'selected_months': len(rows),
                             'outside_selected_mask_months': len(window) - len(rows),
                             'first_return_month': rows[0]['return_month'] if rows else None,
                             'last_return_month': rows[-1]['return_month'] if rows else None,
                             'terminal_x60': rows[-1]['x60'] if rows and rows[-1]['signal'] == coverage[-1]['signal'] else None,
                             **summarize_pairs(pairs)})
            for held in HOLDINGS:
                bounds.append({**label, **summarize_bounds(pairs, held)})
            extras.append({**label, **summarize_extra(rows)})
    return horizons, bounds, extras


def year_table(coverage, flows):
    result = []
    for scope, rows in (('ALL', coverage), ('FULL_MASK', [row for row in coverage if row['mask']])):
        dates_by_year = defaultdict(list)
        pairs_by_year = defaultdict(list)
        for row in rows:
            dates_by_year[row['return_month'][:4]].append(row)
        for row in selected_pairs(flows, rows):
            pairs_by_year[row['return_month'][:4]].append(row)
        for year, dates in dates_by_year.items():
            result.append({'scope': scope, 'management_year': year, 'months': len(dates),
                           **summarize_pairs(pairs_by_year[year])})
    return result


def witnesses(flows):
    largest = max((row for row in flows if row['status'] == 'OK' and row['x60'] >= 16), key=lambda row: row['leaving'])
    result = []
    for case, month, population, removed_all, removed_membership in (
        ('OBSERVED_MARGINS_PEAK', largest['return_month'], largest['x60'], largest['leaving'], largest['exits']),
        ('SYNTHETIC_TIGHT_RETAINED', None, 10, 7, 4),
    ):
        for held in HOLDINGS:
            for cause, removed in (('ANY_DEPARTURE', removed_all), ('MEMBERSHIP_EXIT', removed_membership)):
                row = {'case': case, 'return_month': month, 'population': population, 'departures': removed,
                       'held': held, 'cause': cause}
                if held > population:
                    result.append({**row, 'endpoint': None, 'status': 'UNKNOWN',
                                   **dict.fromkeys(('held_departures', 'held_retained', 'unheld_departures', 'unheld_retained'))})
                else:
                    lo, hi = held_loss_bounds(population, removed, held)
                    for endpoint, value in (('LOWER', lo), ('UPPER', hi)):
                        result.append({**row, 'endpoint': endpoint, 'status': 'OK',
                                       **arrangement(population, removed, held, value)})
    return result
