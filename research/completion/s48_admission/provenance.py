"""Привязка подтверждений к первичным записям одного счета или площадки."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from zoneinfo import ZoneInfo


NEW_YORK = ZoneInfo('America/New_York')
import json


def require(condition, message):
    if not condition:
        raise ValueError(message)


def named(value):
    return isinstance(value, str) and bool(value.strip())


def volume_source(source):
    if not named(source):
        return False
    label = source.casefold().replace('_', '').replace('-', '')
    return any(token in label for token in ('crossstats', 'crossvolume', '/files/crosses'))


def price_only_source(source):
    if not named(source):
        return False
    label = source.casefold().replace('_', '').replace('-', '')
    return any(token in label for token in ('eodsum', 'nocp', 'dailyclose', 'fundclosing'))


def timestamp(value):
    if not isinstance(value, str) or 'T' not in value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.utcoffset() is not None else None


def load_object(payload):
    def checked(pairs):
        record = {}
        for key, value in pairs:
            require(key not in record, f'Повтор поля JSON: {key}')
            record[key] = value
        return record

    return json.loads(payload, object_pairs_hook=checked)


def read_primary_sources(path, payload):
    """Проверить отдельные локальные экспорты до нормализации подтверждений."""
    require('primary_records' not in payload, 'Для импорта нужны отдельные файлы первичных записей')
    directory = path.resolve().parent
    records, used = [], set()
    for source in payload.get('primary_sources', []):
        name = source.get('file')
        require(named(name), 'Пустой путь первичного источника')
        artifact = (directory / name).resolve()
        require(artifact != path.resolve() and artifact.is_relative_to(directory),
                'Первичный источник должен находиться рядом с пакетом')
        require(artifact.is_file(), f'Первичный источник отсутствует: {name}')
        require(artifact not in used, f'Повтор первичного источника: {name}')
        used.add(artifact)
        body = artifact.read_bytes()
        require(sha256(body).hexdigest() == source.get('sha256'), f'Не совпал SHA-256 первичного источника: {name}')
        entries = load_object(body)
        require(isinstance(entries, list), f'Первичный экспорт должен содержать список записей: {name}')
        records.extend(entries)
    return records


def positive_number(value):
    if isinstance(value, bool):
        return False
    try:
        amount = Decimal(str(value))
        return amount.is_finite() and amount > 0
    except InvalidOperation:
        return False


# Каждая ссылка подтверждает конкретные поля и ключ, а не только наличие документа.
ORDER_REFS = {
    'registration_ref': ('registration', ('registered_at',)),
    'admissibility_ref': ('admissibility', ('admissibility', 'decision_at')),
    'outcome_ref': ('order_outcome', ('outcome', 'filled_lots', 'outcome_at')),
    'remainder_resolution_ref': ('order_remainder', ('outcome', 'filled_lots')),
    'deferred_ref': ('deferred_order', ('origin_session', 'deferred_at')),
    'settlement_ref': ('trade_settlement', ('filled_lots', 'outcome_ref', 'settled_at')),
    'settlement_exception_ref': ('settlement_exception', ('outcome_ref', 'settled_at')),
    'availability_ref': ('sale_cash_available', ('settlement_ref', 'settled_at', 'available_at')),
}
ACTION_REFS = {
    'right_ref': ('entitlement', ('right', 'earned_at')),
    'position_continuity_ref': ('position_continuity', ()),
    'terminated_without_payment_ref': ('claim_termination', ('terminated_at',)),
    'conditional_final_amount_ref': ('contingent_final_amount', ('conditional_final_at',)),
    'stock_delivery_ref': ('stock_delivery', ('delivered_at',)),
    'stock_claim_ref': ('stock_claim', ('stock_due_date',)),
    'no_fraction_ref': ('no_fraction', ()),
    'posting_ref': ('dividend_posting', ('posted_at',)),
    'availability_ref': ('dividend_available', ('posting_ref', 'posted_at', 'available_at')),
    'cash_claim_ref': ('cash_claim', ('cash_due_date',)),
    'followup_ref': ('claim_followup', ('cash_claim_ref', 'stock_claim_ref', 'cash_due_date', 'stock_due_date')),
    'early_delivery_ref': ('early_stock_delivery', ('delivered_at',)),
    'early_posting_ref': ('early_cash_posting', ('posted_at',)),
}


def fields(row, *names):
    return {name: row.get(name) for name in names}


def has_print(row):
    return (named(row.get('print_ref')) and named(row.get('source'))
            and not volume_source(row['source']) and not price_only_source(row['source']))


VENUES = {
    'NYSE': 'XNYS', 'NASDAQ': 'XNAS', 'NYSEARCA': 'ARCX',
    'NYSEAMERICAN': 'XASE', 'AMEX': 'XASE', 'BATSBZX': 'BATS', 'BZX': 'BATS', 'CBOEBZX': 'BATS',
}


def venue_key(value):
    key = ''.join(char for char in value.upper() if char.isalnum())
    return VENUES.get(key, key)


def same_primary_venue(mark, market):
    left, right = mark.get('venue'), market.get('venue')
    if not (has_print(market) and market.get('listing') == 'dated' and named(left) and named(right)):
        return True
    return venue_key(left) == venue_key(right)


def claims(table, row, events):
    """Вернуть ожидаемые записи для явно заявленных фактов."""
    physical = fields(row, 'issue', 'session', 'venue')
    if table == 'prices':
        if row.get('price') not in (None, '', 'unverified', 'cta_observed_missing'):
            yield 'mark_ref', 'daily_mark', physical | fields(row, 'source', 'price', 'close')
        if row.get('identity') == 'dated':
            yield 'identity_ref', 'dated_identity', physical | {'identity': row['identity']}
    elif table == 'markets':
        if row.get('listing') == 'dated':
            yield 'listing_ref', 'primary_listing', physical | {'listing': row['listing']}
        if has_print(row):
            trade = physical | fields(row, 'print_ref', 'print_at')
            if 'print_sequence' in row:
                trade['print_sequence'] = row['print_sequence']
            yield 'print_ref', 'venue_trade', trade | fields(row, 'source', 'price', 'size')
            if row.get('trade_status') in ('not_halted', 'halted'):
                status = fields(row, 'trade_status', 'status_at')
                if 'status_sequence' in row:
                    status['status_sequence'] = row['status_sequence']
                yield 'status_ref', 'pre_print_status', trade | status
            if row.get('correction_chain') == 'confirmed':
                yield 'correction_ref', 'trade_corrections', trade | {'correction_chain': row['correction_chain']}
        if row.get('crossstats') is True and named(row.get('crossstats_ref')):
            yield 'crossstats_ref', 'cross_volume', fields(row, 'issue', 'session', 'crossstats_volume')
    elif table == 'books':
        scope = fields(row, 'account', 'signal')
        for ref, kind, fact_names in (
            ('opening_ref', 'opening_book', ('opened_at',)),
            ('closing_ref', 'closing_book', ('closed_at',)),
            ('active_positions_ref', 'active_positions', ('active_issues',)),
            ('pending_ref', 'pending_orders', ('pending_order_ids',)),
            ('reconciliation_ref', 'book_reconciliation',
             ('opening_ref', 'closing_ref', 'active_positions_ref', 'pending_ref')),
        ):
            if named(row.get(ref)):
                yield ref, kind, scope | fields(row, *fact_names)
    elif table == 'coverage' and named(row.get('complete_ref')):
        yield 'complete_ref', 'action_coverage', fields(row, 'account', 'signal', 'issue', 'from', 'through')
    elif table == 'order_plans' and named(row.get('coverage_ref')):
        yield 'coverage_ref', 'order_plan', fields(row, 'account', 'issue', 'session', 'kind', 'order_ids')
    elif table == 'orders':
        scope = fields(row, 'account', 'order_id', 'issue', 'session', 'side', 'lots')
        for ref, (kind, fact_names) in ORDER_REFS.items():
            if named(row.get(ref)):
                yield ref, kind, scope | fields(row, *fact_names)
    elif table == 'events':
        yield 'terms_ref', 'issuer_terms', fields(
            row, 'event_id', 'issue', 'successor_issue', 'kind', 'effective', 'effective_at',
            'scheduled_pay', 'needs_stock', 'needs_cash', 'cash_conditional', 'contingent_payout', 'source',
        )
    elif table == 'actions':
        event = events[row['event_id']]
        scope = fields(row, 'account', 'event_id') | fields(event, 'issue', 'successor_issue', 'effective', 'effective_at')
        for ref, (kind, fact_names) in ACTION_REFS.items():
            if named(row.get(ref)):
                yield ref, kind, scope | fields(row, *fact_names)


TABLES = ('prices', 'markets', 'books', 'coverage', 'orders', 'order_plans', 'events', 'actions')


def canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False)


def validate_claims(data, records, events):
    primary = {}
    seen = set()
    for record in records:
        ref, source, record_id = (record.get(field) for field in ('ref', 'source', 'record_id'))
        require(all(named(value) for value in (ref, source, record_id, record.get('kind'))),
                'Первичная запись без ссылки, источника, типа или ID')
        require(ref not in primary and (record['kind'], source, record_id) not in seen,
                f'Повтор первичной записи: {ref}')
        seen.add((record['kind'], source, record_id))
        primary[ref] = record

    for table in TABLES:
        for row in data.get(table, []):
            for field, value in row.items():
                if field.endswith('_ref') and isinstance(value, str) and value and not named(value):
                    raise ValueError(f'{table}: пустая ссылка {field}')
            if table == 'actions':
                require(row['event_id'] in events, 'Проводка ссылается на отсутствующее событие')
            for ref, kind, facts in claims(table, row, events):
                value = row.get(ref)
                require(named(value), f'{table}: не подтверждено поле {ref}')
                record = primary.get(value)
                require(record is not None, f'{table}: отсутствует первичная запись {ref}')
                require(record['kind'] == kind and canonical(record.get('facts')) == canonical(facts),
                        f'{table}: {ref} не совпадает с типом, ключом или полями первичной записи')
                if kind == 'venue_trade':
                    require(not volume_source(record['source']), 'CrossStats не подтверждает принт')
                    require(not price_only_source(record['source']), 'Дневная котировка не подтверждает принт')
            validate_times(table, row)


def validate_times(table, row):
    if table == 'prices' and named(row.get('mark_ref')):
        require(positive_number(row.get('close')) and named(row.get('venue')) and named(row.get('source')),
                'Цена не связана с положительной номинальной отметкой и площадкой')
    if table == 'markets' and has_print(row):
        at = timestamp(row.get('print_at'))
        require(at and named(row.get('venue')) and positive_number(row.get('price'))
                and positive_number(row.get('size')), 'Принт без даты, площадки, цены или объема')
        require(at.astimezone(NEW_YORK).date().isoformat() == row['session'],
                'Дата принта не совпадает с торговой сессией')
        if row.get('trade_status') in ('not_halted', 'halted'):
            before = timestamp(row.get('status_at'))
            prior_sequence = row.get('status_sequence')
            trade_sequence = row.get('print_sequence')
            sequenced = type(prior_sequence) is int and type(trade_sequence) is int and prior_sequence < trade_sequence
            require(before and (before < at or before == at and sequenced),
                    'Порядок статуса перед принтом не подтвержден')
    if table == 'books':
        for ref, field in (('active_positions_ref', 'active_issues'), ('pending_ref', 'pending_order_ids')):
            if named(row.get(ref)):
                items = row.get(field)
                require(isinstance(items, list) and all(named(item) for item in items)
                        and len(items) == len(set(items)), f'Нет однозначного списка книги {field}')
    if table == 'orders':
        stages = [('decision_at', 'admissibility_ref'), ('registered_at', 'registration_ref'),
                  ('outcome_at', 'outcome_ref')]
        times = [timestamp(row.get(field)) for field, ref in stages if named(row.get(ref))]
        require(all(times) and times == sorted(times), 'Нарушена хронология допуска, регистрации и исхода заявки')
        require(row.get('side') in ('buy', 'sell') and type(row.get('lots')) is int and row['lots'] > 0,
                'Запись заявки без стороны или положительного числа лотов')
        if named(row.get('outcome_ref')) and row.get('outcome') in ('filled', 'partial'):
            execution = timestamp(row.get('outcome_at')).astimezone(NEW_YORK)
            require(execution.date().isoformat() == row['session'], 'Дата исполнения не совпадает с заявкой')
