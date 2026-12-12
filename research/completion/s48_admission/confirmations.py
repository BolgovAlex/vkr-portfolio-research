"""Импорт датированных подтверждений без смешения первичных наблюдений."""

from decimal import Decimal
from hashlib import sha256

from .engine import Evidence, NEW_YORK, PRIMARY, book_timing_reasons, iso_day
from .provenance import (has_print, load_object, named, positive_number, read_primary_sources,
                         require, same_primary_venue, timestamp, venue_key)


SCOPE = {'signal', 'issue', 'session'}
VOLUME = {'crossstats', 'crossstats_ref', 'crossstats_volume'}


def enrich_price(old, new):
    require({'price', 'identity', 'venue', 'source'} <= new.keys() and new['price'] in PRIMARY
            and named(new['source']), 'Неполная запись первичной цены')
    require(old.get('identity') != 'retired', 'Конфликт цены со снятым с торгов выпуском')
    if old.get('price') not in PRIMARY:
        return new
    require(not old.get('venue') or venue_key(old['venue']) == venue_key(new['venue']),
            'Конфликт основной площадки цены')
    require('close' not in old or Decimal(str(old['close'])) == Decimal(str(new['close'])),
            'Конфликт подтвержденной цены')
    # При наличии прежней первичной отметки дополняется только ее датированная идентичность.
    return (old | {'identity': 'dated', 'identity_ref': new['identity_ref']}
            if new['identity'] == 'dated' else old)


def enrich_market(old, new):
    if new.get('crossstats') is True:
        require(named(new.get('crossstats_ref')) and positive_number(new.get('crossstats_volume')),
                'Объем CrossStats без отдельной первичной записи')
    if not new.keys() - SCOPE - VOLUME:
        require(new.get('crossstats') is True, 'Пустое дополнение рыночного ключа')
        return old | {field: new[field] for field in VOLUME}

    required = {'venue', 'source', 'print_ref', 'print_at', 'price', 'size',
                'listing', 'trade_status', 'correction_chain'}
    require(required <= new.keys() and has_print(new), 'Неполная запись принта, статуса и исправлений')
    require(new['listing'] in {'dated', 'unverified'}
            and new['trade_status'] in {'not_halted', 'halted', 'unverified'}
            and new['correction_chain'] in {'confirmed', 'sampled_incomplete', 'unverified'},
            'Недопустимый статус рыночной записи')
    if has_print(old):
        require(new['print_ref'] == old['print_ref'], 'Конфликт подтвержденного ID принта')
        physical = {'venue': venue_key, 'print_at': timestamp, 'price': Decimal, 'size': Decimal}
        for field, normalize in physical.items():
            require(field not in old or normalize(old[field]) == normalize(new[field]),
                    f'Конфликт подтвержденного поля принта {field}')
        for field in ('trade_status', 'listing', 'correction_chain'):
            if old.get(field) not in (None, '', 'unverified', 'sampled_incomplete'):
                require(new[field] == old[field], f'Конфликт подтвержденного рыночного статуса {field}')
        if old.get('correction_chain') == 'sampled_incomplete':
            require(new['correction_chain'] != 'unverified', 'Потеря подтвержденной проверки исправлений')

    result = {field: value for field, value in new.items() if field not in VOLUME}
    # Объем сохраняет собственную запись и никогда не меняет источник принта.
    stats = new if new.get('crossstats') is True else old
    result.update({field: stats[field] for field in VOLUME if field in stats})
    return result


def check_scope(extra, windows):
    scopes = {window.signal: window for window in windows}
    for market in (extra.prices, extra.markets):
        for signal, issue, day in market:
            window = scopes.get(signal)
            require(window and issue in window.issues and day in window.sessions,
                    'Рыночная запись за пределами замороженного сценария')
    for signal, book in extra.books.items():
        window = scopes.get(signal)
        require(window and named(book.get('account')), 'Книга не привязана к сигналу и счету')
        if named(book.get('opening_ref')):
            opened = timestamp(book.get('opened_at'))
            require(opened and window.signal <= opened.astimezone(NEW_YORK).date().isoformat()
                    and 'opening_book_after_cutoff' not in book_timing_reasons(window, extra),
                    'Открытие книги позднее отсечки или вне сигнала')
        if named(book.get('closing_ref')):
            require(timestamp(book.get('closed_at')) == timestamp(window.closing_at),
                    'Время закрытия книги не совпадает с границей')
    for (signal, issue, _), row in extra.coverage.items():
        window = scopes.get(signal)
        require(window and issue in window.issues, 'Покрытие действий за пределами выпуска или окна')
        if named(row.get('complete_ref')):
            first, last = window.sessions[0], window.sessions[-1]
            require(iso_day(row.get('from')) and iso_day(row.get('from')) <= first
                    and iso_day(row.get('through')) >= last, 'Источник действий покрывает только часть окна')
    for signal, issue in extra.event_links:
        require(signal in scopes and issue in scopes[signal].issues, 'Связь события за пределами заморозки')
    require(extra.account_event_links.keys() <= scopes.keys(), 'Событие счета за пределами заморозки')
    target_issues = {(issue, day) for window in windows for issue in window.issues for day in window.sessions}
    require(all((issue, day) in target_issues for (_, issue, day) in extra.order_plans),
            'План за пределами замороженного выпуска или даты')


def load_confirmations(path, expected, target, windows):
    if path is None:
        return None
    body = path.read_bytes()
    require(expected and sha256(body).hexdigest() == expected, 'Не совпал SHA-256 подтверждений')
    payload = load_object(body)
    require('windows' not in payload and 'settlements' not in payload,
            'Подтверждения не могут изменять календарь или стандартный расчет')
    records = read_primary_sources(path, payload)
    _, extra = Evidence.from_mapping(payload, primary_records=records, known_events=target.events)
    check_scope(extra, windows)

    # Сначала проверить все ключи. Непринятый пакет не меняет даже граф в памяти.
    staged = {}
    for name in ('prices', 'markets', 'events', 'event_links', 'account_event_links',
                 'books', 'coverage', 'orders', 'order_plans', 'actions'):
        current, added = getattr(target, name), getattr(extra, name)
        updates = {}
        for key, value in added.items():
            if name == 'prices':
                updates[key] = enrich_price(current.get(key, {}), value)
            elif name == 'markets':
                updates[key] = enrich_market(current.get(key, {}), value)
            elif name in {'event_links', 'account_event_links'}:
                updates[key] = tuple(sorted(set(current.get(key, ())) | set(value)))
            else:
                require(key not in current or current[key] == value, f'Конфликт записи {name} по ключу {key}')
                updates[key] = value
        staged[name] = updates
    for key in staged['prices'].keys() | staged['markets'].keys():
        mark = staged['prices'].get(key, target.prices.get(key, {}))
        market = staged['markets'].get(key, target.markets.get(key, {}))
        require(same_primary_venue(mark, market), 'Конфликт основной площадки цены и принта')
    for name, updates in staged.items():
        getattr(target, name).update(updates)
    return expected
