"""Ретроспективное сопоставление технических ключей R102 и очередь документов."""

from bisect import bisect_left
from collections import defaultdict
from datetime import date


UNVERIFIED = dict.fromkeys(('identity_status', 'position_status', 'exit_terms_status', 'right_status',
                            'settlement_status', 'cash_status'), 'UNKNOWN')


class InputError(ValueError):
    pass


def iso_date(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise InputError(f'INVALID_DATE {value!r}')
    return value


def shift_month(month, count):
    year, number = map(int, month.split('-'))
    next_year, index = divmod(year * 12 + number - 1 + count, 12)
    return f'{next_year:04d}-{index + 1:02d}'


def month_distance(start, end):
    return (int(end[:4]) - int(start[:4])) * 12 + int(end[5:7]) - int(start[5:7])


def flag(value):
    if value == '':
        return None
    if value not in ('0', '1'):
        raise InputError(f'INVALID_FLAG {value!r}')
    return int(value)


def signal_pool(rows):
    """P по одному срезу сигнала, значение None обозначает неизвестную пригодность."""
    result = {}
    for row in rows:
        series = row['series']
        if series in result:
            raise InputError(f'DUPLICATE_SERIES {row["signal"]} {series}')
        history = int(row['history_adj']) if row['history_adj'] else None
        if history is not None and not 0 <= history <= 253:
            raise InputError(f'INVALID_HISTORY {row["signal"]} {series}')
        conflict = flag(row['conflict'])
        if conflict == 1 or (history is not None and history < 253):
            result[series] = 0
        elif history is None or conflict is None:
            result[series] = None
        else:
            result[series] = 1
    return result


def track_request(event, horizon, observed_through):
    """Окно начинается после первого закрытия с установленным отсутствием старого spell."""
    anchor = event['month_end'][:7]
    through = shift_month(anchor, horizon)
    observed = min(through, observed_through[:7])
    return_date = event['return_observed_on']
    seen_return = bool(return_date and return_date[:7] <= observed)
    censored = observed < through
    if seen_return:
        followup = 'NEW_SPELL_SEEN'
    elif censored:
        followup = 'RIGHT_CENSORED'
    else:
        followup = 'OLD_SPELL_ABSENT_NO_RETURN_SEEN'
    return {
        'signal': event['signal'], 'series': event['series'], 'spell': event['spell'],
        'month_end': event['month_end'], 'p': event['p'], 'followup_months': horizon,
        'through_month': through, 'observed_through_month': observed,
        'observed_followup_months': month_distance(anchor, observed),
        'cross_year_requested': int(through[:4] > anchor[:4]),
        'cross_year_observed': int(observed[:4] > anchor[:4]),
        'right_censored': int(censored), 'followup': followup,
        'return_observed_in_window': return_date if seen_return else '',
        **UNVERIFIED,
        'required_documents': (
            'DATED_IDENTITY_AND_REENTRY_LINK' if seen_return else 'DATED_IDENTITY_AND_EXIT_TERMS'
        ) + '|POSITION_AND_EXECUTION|ENTITLEMENT_AND_PAYMENT|SETTLEMENT_AND_SPENDABILITY',
    }


def source_index(calendar_rows, series_rows):
    calendar = {}
    for row in calendar_rows:
        signal = iso_date(row['signal'])
        month = signal[:7]
        if month in calendar:
            raise InputError(f'DUPLICATE_CALENDAR_MONTH {month}')
        calendar[month] = (signal, int(row['intervals']) if row['intervals'] else None)
    by_signal = defaultdict(dict)
    appearances = defaultdict(list)
    spell_owner = {}
    latest_spell = {}
    for row in series_rows:
        signal, series, spell = row['signal'], row['series'], row['spell']
        if not series or not spell or calendar.get(signal[:7], (None,))[0] != signal:
            raise InputError(f'INVALID_SERIES_KEY {signal} {series} {spell}')
        if series in by_signal[signal]:
            raise InputError(f'DUPLICATE_SERIES {signal} {series}')
        if spell_owner.setdefault(spell, series) != series:
            raise InputError(f'AMBIGUOUS_SPELL {spell}')
        by_signal[signal][series] = row
        appearances[series].append((signal, spell))
        latest_spell[spell] = max(signal, latest_spell.get(spell, signal))
    for signal, count in calendar.values():
        found = len(by_signal[signal])
        if (count is None and found) or (count is not None and count != found):
            raise InputError(f'INCOMPLETE_SERIES_SLICE {signal} {count} {found}')
    for dates in appearances.values():
        dates.sort()
    return calendar, by_signal, appearances, latest_spell


def retrospective_index(after_rows, by_signal, calendar):
    outcome = {}
    bounds = {}
    for row in after_rows:
        signal, series = row['signal'], row['series']
        key = signal, series
        if key in outcome:
            raise InputError(f'DUPLICATE_AFTER_KEY {signal} {series}')
        if series not in by_signal.get(signal, {}):
            raise InputError(f'UNMATCHED_AFTER_KEY {signal} {series}')
        next_session = iso_date(row['next_session'])
        month_end = iso_date(row['month_end'])
        return_month = shift_month(signal[:7], 1)
        if (not signal < next_session <= month_end or next_session[:7] != return_month
                or calendar.get(return_month, (None,))[0] != month_end):
            raise InputError(f'INVALID_AFTER_DATES {signal} {series}')
        if bounds.setdefault(signal, (next_session, month_end)) != (next_session, month_end):
            raise InputError(f'INCONSISTENT_AFTER_DATES {signal}')
        outcome[key] = row
    return outcome


def exit_record(row, after, pool_value, appearances, cutoff):
    following = appearances[row['series']]
    boundary = after['month_end']
    index = bisect_left(following, (boundary, ''))
    return_on, return_spell = following[index] if index < len(following) else ('', '')
    next_mark = flag(after['close_next'])
    end_mark = flag(after['close_end'])
    mask = {(1, 1): 'BOTH', (0, 1): 'NO_NEXT', (1, 0): 'NO_END', (0, 0): 'NEITHER'}
    return {
        'signal': row['signal'], 'series': row['series'], 'spell': row['spell'], 'p': pool_value,
        'next_session': after['next_session'], 'month_end': boundary,
        'close_next': next_mark, 'close_end': end_mark, 'mark_status': mask.get((next_mark, end_mark), 'UNKNOWN'),
        'return_observed_on': return_on, 'return_spell': return_spell,
        'months_absent_before_return': month_distance(boundary, return_on) if return_on else None,
        'return_status': 'NEW_SPELL_SEEN' if return_on else 'UNKNOWN', 'observed_through': cutoff,
        'exit_cross_year': int(row['signal'][:4] != boundary[:4]),
        'return_cross_year': int(boundary[:4] != return_on[:4]) if return_on else None,
        **UNVERIFIED,
    }


def monthly_counts(month, return_month, selected, known_members, exits):
    members_known = known_members == len(selected)

    def missing_count(fields):
        flags = [tuple(event[field] for field in fields) for event in exits]
        if not members_known or any(None in values and 1 not in values for values in flags):
            return None
        return sum(not any(values) for values in flags)

    return {
        'month': month, 'return_month': return_month, 'rows': len(selected),
        'exits': len(exits) if members_known else None,
        'exit_no_next': missing_count(('close_next',)), 'exit_no_end': missing_count(('close_end',)),
        'exit_no_both': missing_count(('close_next', 'close_end')),
        'exit_p': sum(event['p'] == 1 for event in exits) if members_known and all(
            event['p'] is not None for event in exits) else None,
        'p_rows': sum(value == 1 for value in selected.values()),
        'p_unknown_rows': sum(value is None for value in selected.values()),
        'observed_exits': len(exits), 'member_unknown_rows': len(selected) - known_members,
        'mark_unknown_exits': sum(event['mark_status'] == 'UNKNOWN' for event in exits),
    }


def build_registry(target, calendar_rows, series_rows, after_rows):
    calendar, by_signal, appearances, latest_spell = source_index(calendar_rows, series_rows)
    pools = {signal: signal_pool(rows.values()) for signal, rows in by_signal.items()}
    observed = sorted(signal for signal, count in calendar.values() if count is not None)
    if not observed or any(shift_month(start[:7], 1) != end[:7] for start, end in zip(observed, observed[1:])):
        raise InputError('INCOMPLETE_OBSERVATION_CALENDAR')
    cutoff = observed[-1]
    outcomes = retrospective_index(after_rows, by_signal, calendar)
    months, registry, requests = [], [], []
    for month, return_month in target:
        if return_month != shift_month(month, 1):
            raise InputError(f'INVALID_MANAGEMENT_MONTH {month} {return_month}')
        signal, size = calendar.get(month, ('', None))
        month_end, end_size = calendar.get(return_month, ('', None))
        if size is None or end_size is None:
            raise InputError(f'UNAVAILABLE_TARGET_SLICE {month} {return_month}')
        selected = pools[signal]
        exits = []
        known_members = 0
        for series, row in sorted(by_signal[signal].items()):
            after = outcomes.get((signal, series))
            member = flag(after['member_end']) if after else None
            if member is None:
                continue
            known_members += 1
            spell = row['spell']
            next_spell = by_signal[month_end].get(series, {}).get('spell')
            if bool(member) != (next_spell == spell) or (member == 0 and latest_spell[spell] > signal):
                raise InputError(f'INCONSISTENT_MEMBERSHIP {signal} {series} {spell}')
            if member == 0:
                event = exit_record(row, after, selected[series], appearances, cutoff)
                exits.append(event)
                requests.extend(track_request(event, horizon, cutoff) for horizon in (1, 3))
        registry.extend(exits)
        counts = monthly_counts(month, return_month, selected, known_members, exits)
        counts['status'] = 'UNKNOWN' if (any(value is None for value in counts.values())
                                         or counts['p_unknown_rows'] or counts['mark_unknown_exits']) else 'OK'
        months.append(counts)
    return months, registry, requests, calendar, pools
