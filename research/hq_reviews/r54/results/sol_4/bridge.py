"""Автономный прием искусственного ценового префикса R54"""

import csv
from pathlib import Path


SCOPE = 'SYNTHETIC_ONLY'
UNIVERSE_FIELDS = ('security_id', 'correction_tick', 'need_price', 'need_events', 'scope')
VERSION_FIELDS = ('session', 'security_id', 'version', 'available_tick', 'cents', 'scope')
MAX_TICK = 19
UNIVERSE_SIZE = 24


def _rows(path, fields):
    try:
        with path.open('r', encoding='utf-8-sig', newline='') as handle:
            reader = csv.DictReader(handle, strict=True)
            if tuple(reader.fieldnames or ()) != fields:
                raise ValueError(f'{path.name}: unexpected header')
            yield from reader
    except (OSError, UnicodeError, csv.Error) as error:
        raise ValueError(f'{path.name}: missing or malformed CSV') from error


def _integer(value, key):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f'{key}: expected a nonnegative integer')
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f'{key}: invalid integer') from error


def _full_row(row, key):
    if None in row or not all(isinstance(value, str) for value in row.values()):
        raise ValueError(f'{key}: incomplete row')


def _price_schedule(folder):
    ids = set()
    schedule = {}
    for row in _rows(folder / 'universe.csv', UNIVERSE_FIELDS):
        sid = row['security_id']
        key = f'universe.csv/{sid}'
        _full_row(row, key)
        if not sid or sid in ids or row['scope'] != SCOPE or row['need_events'] != 'YES':
            raise ValueError(f'{key}: invalid or duplicate universe row')
        ids.add(sid)
        if row['need_price'] == 'YES':
            schedule[sid] = _integer(row['correction_tick'], key)
        elif row['need_price'] != 'NO' or row['correction_tick'] != '':
            raise ValueError(f'{key}: inconsistent price requirement')
    if len(ids) != UNIVERSE_SIZE or len(schedule) != MAX_TICK:
        raise ValueError('universe.csv: incomplete price universe')
    if any(schedule[sid] != tick for tick, sid in enumerate(sorted(schedule), 1)):
        raise ValueError('universe.csv: correction schedule differs from security order')
    return schedule


def _visible_versions(folder, tick, schedule):
    by_key = {}
    seen_times = set()
    for row in _rows(folder / 'versions.csv', VERSION_FIELDS):
        at = _integer(row['available_tick'], 'versions.csv/available_tick')
        if at > tick:
            continue
        sid = row['security_id']
        key = f'versions.csv/{sid}@{at}'
        _full_row(row, key)
        if sid not in schedule or row['session'] != 'S' or row['scope'] != SCOPE:
            raise ValueError(f'{key}: wrong session, scope or security')
        revision = _integer(row['version'], key)
        price = _integer(row['cents'], key)
        if price == 0:
            raise ValueError(f'{key}: zero quote')
        identity = sid, revision
        time_key = sid, at
        if identity in by_key:
            raise ValueError(f'{key}: duplicate version {revision}')
        if time_key in seen_times:
            raise ValueError(f'{key}: ambiguous publication time')
        by_key[identity] = {'version': revision, 'available_tick': at, 'cents': price}
        seen_times.add(time_key)
    return by_key


def selected_versions(folder, tick):
    """Вернуть записи 19 цен, выбрав только опубликованное к срезу"""
    if type(tick) is not int or not 0 <= tick <= MAX_TICK:
        raise ValueError('tick: expected an integer from 0 to 19')
    folder = Path(folder)
    schedule = _price_schedule(folder)
    seen = _visible_versions(folder, tick, schedule)

    for (sid, revision), row in seen.items():
        expected = 0 if revision == 1 else schedule[sid] if revision == 2 else None
        if expected != row['available_tick']:
            raise ValueError(f'versions.csv/{sid}: version {revision} violates the correction schedule')

    result = {}
    for sid, correction_tick in sorted(schedule.items()):
        required = (1, 2) if correction_tick <= tick else (1,)
        for revision in required:
            if (sid, revision) not in seen:
                raise ValueError(f'versions.csv/{sid}@{tick}: missing required version {revision}')
        result[sid] = seen[sid, required[-1]]
    return result


def quotes(folder, tick):
    """Вернуть цены в целых центах для общей сборки R54"""
    return {sid: row['cents'] for sid, row in selected_versions(folder, tick).items()}
