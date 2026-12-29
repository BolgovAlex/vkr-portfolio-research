"""Помесячная диагностика состава и закрытий по выданным проекциям R103."""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date


class ArchiveError(ValueError):
    pass


def iso_day(text):
    if date.fromisoformat(text).isoformat() != text:
        raise ArchiveError(f'INVALID_DATE {text!r}')
    return text


def shift(month, count):
    year, number = map(int, month.split('-'))
    target_year, index = divmod(year * 12 + number - 1 + count, 12)
    return f'{target_year:04d}-{index + 1:02d}'


def distance(first, last):
    return (int(last[:4]) - int(first[:4])) * 12 + int(last[5:7]) - int(first[5:7])


def as_flag(value):
    if value == '':
        return None
    if value not in ('0', '1'):
        raise ArchiveError(f'INVALID_MASK_VALUE {value!r}')
    return int(value)


def number(value):
    return int(value) if value != '' else None


def series_index(calendar, series_rows):
    by_date = defaultdict(dict)
    appearances = defaultdict(list)
    spell_owner = {}
    last_by_spell = {}
    for row in series_rows:
        day, series, spell = row['signal'], row['series'], row['spell']
        if day not in calendar or not series or not spell:
            raise ArchiveError(f'INVALID_SERIES_KEY {day} {series} {spell}')
        if series in by_date[day]:
            raise ArchiveError(f'DUPLICATE_SERIES_KEY {day} {series}')
        if spell_owner.setdefault(spell, series) != series:
            raise ArchiveError(f'AMBIGUOUS_SPELL {spell}')
        history, conflict = number(row['history_adj']), as_flag(row['conflict'])
        if history is not None and not 0 <= history <= 253:
            raise ArchiveError(f'INVALID_HISTORY {day} {series}')
        if conflict == 1 or (history is not None and history < 253):
            eligible = 0
        elif history is None or conflict is None:
            eligible = None
        else:
            eligible = 1
        by_date[day][series] = spell, eligible
        appearances[series].append((day, spell))
        last_by_spell[spell] = max(last_by_spell.get(spell, day), day)
    for day, expected in calendar.items():
        if len(by_date.get(day, {})) != (expected if expected is not None else 0):
            raise ArchiveError(f'INCOMPLETE_SERIES_SLICE {day}')
    for appearances_of_one in appearances.values():
        appearances_of_one.sort()
    return by_date, appearances, last_by_spell


def after_index(calendar, by_date, after_rows):
    days = dict(zip(calendar, list(calendar)[1:]))
    after = defaultdict(dict)
    first_sessions = {}
    for row in after_rows:
        day, series = row['signal'], row['series']
        if series not in by_date.get(day, {}):
            raise ArchiveError(f'UNMATCHED_AFTER_KEY {day} {series}')
        if series in after[day]:
            raise ArchiveError(f'DUPLICATE_AFTER_KEY {day} {series}')
        next_day, end = iso_day(row['next_session']), iso_day(row['month_end'])
        if (end != days.get(day) or not day < next_day <= end or next_day[:7] != end[:7]
                or first_sessions.setdefault(day, next_day) != next_day):
            raise ArchiveError(f'INCONSISTENT_AFTER_DATES {day} {series}')
        member = as_flag(row['member_end'])
        actual = by_date.get(end, {}).get(series, (None,))[0] == by_date[day][series][0]
        if calendar[end] is not None and member is not None and bool(member) != actual:
            raise ArchiveError(f'INCONSISTENT_MEMBERSHIP {day} {series}')
        after[day][series] = (end, next_day, as_flag(row['close_end']), as_flag(row['close_next']),
                              as_flag(row['adj_end']), member)
    return after


def update_history(by_date, after, prior, signal, confirmed, possible):
    next_confirmed, next_possible = {}, {}
    for series, (spell, p) in by_date.get(prior, {}).items():
        period = after.get(prior, {}).get(series)
        end, adj, member = (period[0], period[4], period[5]) if period else (None, None, None)
        identity = series, spell
        if end is not None and end >= signal:
            raise ArchiveError(f'HISTORY_END_NOT_BEFORE_SIGNAL {prior} {series} {signal}')
        if p == adj == member == 1 and end is not None:
            next_confirmed[identity] = confirmed.get(identity, 0) + 1
        if 0 not in (p, adj, member):
            next_possible[identity] = possible.get(identity, 0) + 1
    return next_confirmed, next_possible


def pools_by_signal(calendar, by_date, after):
    """P использует текущую строку, H60 получает только закрывшееся прошлое t-61..t-2."""
    days = list(calendar)
    confirmed, possible = {}, {}
    known_months = 0
    for i, signal in enumerate(days):
        if i >= 2:
            prior = days[i - 2]
            if calendar[prior] is None:
                known_months = 0
                confirmed, possible = {}, {}
            else:
                known_months += 1
                confirmed, possible = update_history(by_date, after, prior, signal, confirmed, possible)
        if calendar[signal] is None:
            continue
        current = by_date.get(signal, {})
        p = {series for series, (_, status) in current.items() if status == 1}
        p_unknown = {series for series, (_, status) in current.items() if status is None}
        if known_months < 60:
            yield signal, p, p_unknown, None, 'HISTORY_SLICE_UNKNOWN'
            continue
        h60 = {series for series in p if confirmed.get((series, current[series][0]), 0) >= 60}
        h60_possible = {series for series in p | p_unknown if possible.get((series, current[series][0]), 0) >= 60}
        if h60_possible != h60:
            yield signal, p, p_unknown, None, 'HISTORY_KEY_UNKNOWN'
        else:
            yield signal, p, p_unknown, h60, 'OK'


def look_ahead(series, end, appearances, cutoff):
    episodes = appearances[series]
    index = bisect_left(episodes, (end, ''))
    if index < len(episodes):
        return_on, return_spell = episodes[index]
        lag = distance(end, return_on)
        return return_on, return_spell, lag, lag, 0, int(lag <= 12)
    observed = distance(end, cutoff)
    return '', '', None, observed, 1, None if observed < 12 else 0


def exit_row(signal, series, spell, period, p, h60, appearances, cutoff, origin):
    end, next_session, end_price, next_price, _, _ = period
    new_day, new_spell, lag, observed, censored, observed_by_12 = look_ahead(series, end, appearances, cutoff)
    return {
        'signal': signal, 'return_month': end[:7], 'series': series, 'spell': spell, 'scope': origin,
        'next_session': next_session, 'month_end': end, 'close_next': next_price, 'close_end': end_price,
        'p': p, 'h60': h60, 'exit_cross_year': int(signal[:4] != end[:4]),
        'return_observed_on': new_day, 'return_spell': new_spell, 'months_to_observed_return': lag,
        'return_cross_year': int(new_day[:4] != end[:4]) if new_day else None,
        'return_followup_months': observed, 'return_right_censored': censored, 'return_within_12m': observed_by_12,
        'return_status': 'NEW_SPELL_SEEN' if new_day else 'UNKNOWN',
        'issue_identity': 'UNKNOWN', 'actual_position': 'UNKNOWN', 'exit_terms': 'UNKNOWN',
        'exit_price': 'UNKNOWN', 'payment_and_spendability': 'UNKNOWN',
    }


def outcomes_for(keys, after):
    members = [after.get(key) for key in keys]
    unknown_members = sum(row is None or row[5] is None for row in members)
    unknown_marks = sum(row is None or row[2] is None for row in members)
    exits = [row for row in members if row is not None and row[5] == 0]
    no_end = sum(row[2] == 0 for row in members if row is not None)
    exit_no_end = sum(row[2] == 0 for row in exits)
    ambiguous_exit_end = any(row is None or (row[5] is None and row[2] != 1)
                             or (row[5] == 0 and row[2] is None) for row in members)
    return (None if unknown_members else len(exits), None if unknown_marks else no_end,
            None if ambiguous_exit_end else exit_no_end, unknown_members, unknown_marks)


def archive_counts(calendar_rows, series_rows, after_rows, coverage):
    calendar, mask = {}, {}
    for row in calendar_rows:
        signal = iso_day(row['signal'])
        if signal in calendar or (calendar and shift(next(reversed(calendar))[:7], 1) != signal[:7]):
            raise ArchiveError(f'INVALID_CALENDAR_ORDER {signal}')
        calendar[signal], mask[signal] = number(row['intervals']), as_flag(row['mask1990'])
    current, appearances, last_by_spell = series_index(calendar, series_rows)
    after = after_index(calendar, current, after_rows)
    cutoff = next(reversed(calendar))
    expected = {row['signal']: row for row in coverage}
    days = list(calendar)
    last_masks = {day: int(i >= 61 and all(mask[d] == 1 for d in days[i - 61:i + 1]))
                  for i, day in enumerate(days)}
    months, exits = [], []
    for signal, p, p_unknown, h60, reason in pools_by_signal(calendar, current, after):
        if signal == cutoff:
            continue
        source = expected.get(signal)
        selected = current.get(signal, {})
        following = after.get(signal, {})
        for series, period in sorted(following.items()):
            if period[5] == 0:
                spell, is_p = selected[series]
                if last_by_spell[spell] > signal:
                    raise ArchiveError(f'REUSED_OLD_SPELL {signal} {series} {spell}')
                exits.append(exit_row(signal, series, spell, period, is_p,
                                      None if h60 is None else int(series in h60), appearances, cutoff,
                                      'Y50' if source is not None else 'WARMUP'))
        if source is None:
            continue
        base = (len(selected), None if p_unknown else len(p), None if h60 is None else len(h60), last_masks[signal])
        if base != tuple(number(source[field]) for field in ('rows', 'p', 'h60', 'full_mask')):
            raise ArchiveError(f'COVERAGE_CONTROL_MISMATCH {signal} computed={base}')
        all_exits, all_no_end, all_exit_no_end, unknown_members, unknown_marks = outcomes_for(selected, following)
        p_exits, p_no_end, p_exit_no_end = outcomes_for(p, following)[:3] if not p_unknown else (None,) * 3
        h_exits, h_no_end, h_exit_no_end = outcomes_for(h60, following)[:3] if h60 is not None else (None,) * 3
        months.append({
            'signal': signal, 'return_month': source['return_month'], 'rows': base[0], 'p': base[1], 'h60': base[2],
            'exits': all_exits, 'p_exits': p_exits, 'p_no_end': p_no_end, 'p_exit_no_end': p_exit_no_end,
            'h60_exits': h_exits, 'h60_no_end': h_no_end, 'h60_exit_no_end': h_exit_no_end,
            'full_mask': base[3], 'all_no_end': all_no_end, 'all_exit_no_end': all_exit_no_end,
            'unknown_membership_rows': unknown_members, 'unknown_close_end_rows': unknown_marks,
            'h60_status': reason, 'outcome_status': 'UNKNOWN' if unknown_members or unknown_marks else 'OK',
        })
    if [row['signal'] for row in months] != [row['signal'] for row in coverage]:
        raise ArchiveError('INCOMPLETE_COVERAGE_CALENDAR')
    return months, exits, calendar, appearances


def episode_counts(exits):
    dates = Counter(row['return_month'][:4] for row in exits if row['close_end'] == 0)
    return {
        'exits': len(exits), 'exit_no_end': sum(dates.values()), 'years_with_exit_no_end': len(dates),
        'exit_spells': len({row['spell'] for row in exits}), 'exit_series': len({row['series'] for row in exits}),
        'exit_no_end_spells': len({row['spell'] for row in exits if row['close_end'] == 0}),
        'exit_no_end_series': len({row['series'] for row in exits if row['close_end'] == 0}),
        'return_observed': sum(row['return_right_censored'] == 0 for row in exits),
        'return_right_censored': sum(row['return_right_censored'] for row in exits),
        'return_status_12m_unknown': sum(row['return_within_12m'] is None for row in exits),
        'signal_to_exit_cross_year': sum(row['exit_cross_year'] for row in exits),
        'exit_to_observed_return_cross_year': sum(row['return_cross_year'] == 1 for row in exits),
        'top_five_management_years': '|'.join(f'{year}={count}' for year, count in sorted(
            dates.items(), key=lambda item: (-item[1], item[0]))[:5]),
        'potential_price_exposures_among_observed_exit_gaps': sum(dates.values()),
        'actual_exit_price_exposures': 'UNKNOWN',
    }
