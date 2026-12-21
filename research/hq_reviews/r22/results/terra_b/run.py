#!/usr/bin/env python3
"""Условные права из исходов и независимой описи пакетов R22"""
import csv
from datetime import date
from fractions import Fraction
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile

MODELS = ('H', 'B', 'M')
START = '2019-12-31'
SIGNALS = ('2019-12-31', '2020-01-31')
CUTS = ('2020-01-31', '2020-02-03')
HEADERS = {
    'calendar.csv': ('date',),
    'packets.csv': ('model', 'signal', 'execution', 'order_count', 'orders_sha256'),
    'orders.csv': ('model', 'signal', 'execution', 'security_id', 'held_at_signal', 'signed_order', 'signal_mark_usd', 'order_limit_usd'),
    'fills.csv': ('model', 'signal', 'execution', 'security_id', 'archived_fill', 'fill_price_usd'),
    'market/2019-12-31/events.csv': ('date', 'security_id', 'per_share_usd', 'scheduled_date'),
    'market/2020-01-31/events.csv': ('date', 'security_id', 'per_share_usd', 'scheduled_date'),
}
EVENT_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')
DIAGNOSTIC_FIELDS = ('model', 'security_id', 'origin', 'previous_close', 'held_shares', 'per_share_usd',
                     'scheduled_date', 'amount_usd', 'payment_status', 'basis_status', 'status', 'reason')
OPEN_FIELDS = ('model', 'security_id', 'origin', 'scheduled_date', 'held_shares', 'per_share_usd',
               'amount_usd', 'basis_status', 'status')
UNKNOWN = 'UNKNOWN'

_spec = importlib.util.spec_from_file_location('r22_packets', Path(__file__).resolve().parents[2] / 'packets.py')
packets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(packets)


class Problem(Exception):
    def __init__(self, status, key, field, reason):
        super().__init__(reason)
        self.detail = {'status': status, 'key': key, 'field': field, 'reason': reason}


def issue(status, key, field, reason):
    return {'status': status, 'key': key, 'field': field, 'reason': reason}


def fail(status, key, field, reason):
    raise Problem(status, key, field, reason)


def text(value, key, field):
    if value is None or value in ('', UNKNOWN):
        fail(UNKNOWN, key, field, 'обязательное значение отсутствует')
    if value != value.strip():
        fail('STOP', key, field, 'пробелы в ключе')
    return value


def iso(value, key, field):
    value = text(value, key, field)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        fail('STOP', key, field, 'ожидалась дата ISO')
    if parsed.isoformat() != value:
        fail('STOP', key, field, 'ожидалась дата ISO YYYY-MM-DD')
    return value


def amount(value, key, field, signed=False):
    if value is None or value.strip() in ('', UNKNOWN):
        fail(UNKNOWN, key, field, 'значение отсутствует')
    try:
        result = Fraction(value.strip())
    except (ValueError, ZeroDivisionError, OverflowError):
        fail('STOP', key, field, 'ожидалось точное число или дробь p/q')
    if not signed and result < 0:
        fail('STOP', key, field, 'ставка не может быть отрицательной')
    return result


def exact(value):
    if value is None:
        return UNKNOWN
    if value == 0:
        return '0'
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        return str(value)
    scale = max(twos, fives)
    integer = abs(value.numerator) * (10 ** scale // value.denominator)
    digits = str(integer).rjust(scale + 1, '0')
    sign = '-' if value < 0 else ''
    if scale == 0:
        return sign + digits
    left, right = digits[:-scale], digits[-scale:].rstrip('0')
    return sign + left + ('.' + right if right else '')


def read_csv(root, relative):
    path = root / relative
    try:
        root_path = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
        if resolved != root_path / relative:
            fail('STOP', {'file': relative}, 'path', 'вход должен находиться под своим именем внутри папки входов')
        with resolved.open(newline='', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file, strict=True)
            if tuple(reader.fieldnames or ()) != HEADERS[relative]:
                fail('STOP', {'file': relative}, 'header', 'неверный состав или порядок полей')
            result = []
            for line, row in enumerate(reader, 2):
                if None in row or any(value is None for value in row.values()):
                    fail('STOP', {'file': relative, 'line': line}, 'row', 'неверное число полей')
                result.append(row)
            return result
    except FileNotFoundError:
        fail(UNKNOWN, {'file': relative}, 'file', 'обязательный вход отсутствует')
    except (OSError, UnicodeError, csv.Error, RuntimeError) as error:
        fail('STOP', {'file': relative}, 'file', 'не удалось прочитать CSV: ' + type(error).__name__)


def calendar_info(rows):
    dates = []
    for line, row in enumerate(rows, 2):
        value = iso(row.get('date'), {'file': 'calendar.csv', 'line': line}, 'date')
        if dates and value <= dates[-1]:
            fail('STOP', {'date': value}, 'calendar', 'даты должны быть уникальны и строго возрастать')
        dates.append(value)
    if not dates or dates[0] != START or dates[-1] not in CUTS or SIGNALS[1] not in dates:
        fail(UNKNOWN, {'file': 'calendar.csv'}, 'scope', 'подтверждены только два закрепленных окна')
    return dates


def fill_key(row, calendar_set):
    model = text(row.get('model'), {'file': 'fills.csv'}, 'model')
    if model not in MODELS:
        fail('STOP', {'model': model}, 'model', 'неизвестная книга')
    signal = iso(row.get('signal'), {'model': model}, 'signal')
    execution = iso(row.get('execution'), {'model': model, 'signal': signal}, 'execution')
    security = text(row.get('security_id'), {'model': model, 'signal': signal, 'execution': execution}, 'security_id')
    key = {'model': model, 'signal': signal, 'execution': execution, 'security_id': security}
    if signal not in calendar_set or execution not in calendar_set or signal >= execution:
        fail('STOP', key, 'execution', 'сигнал и исполнение должны быть сессиями, исполнение позже сигнала')
    return model, signal, execution, security


def event_key(row, source, dates):
    raw_date = row.get('date')
    ex = iso(raw_date, {'file': source}, 'date')
    security = text(row.get('security_id'), {'file': source, 'date': ex}, 'security_id')
    key = {'file': source, 'date': ex, 'security_id': security}
    if ex not in set(dates) or ex == START:
        fail('STOP', key, 'date', 'ex должна быть сессией после исходного состояния')
    if source.startswith('market/2019-12-31/') and not (START < ex <= '2020-01-31'):
        fail('STOP', key, 'date', 'событие вне первого периода')
    if source.startswith('market/2020-01-31/') and not ('2020-01-31' < ex <= dates[-1]):
        fail('STOP', key, 'date', 'событие вне второго периода')
    return ex, security


def csv_bytes(fields, records):
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return buffer.getvalue().encode('utf-8')


def market_info(sources, dates, issues):
    found = {}
    duplicates = set()
    for source, rows in sources:
        for row in rows:
            try:
                key = event_key(row, source, dates)
            except Problem as error:
                issues.append(error.detail)
                continue
            if key in found or key in duplicates:
                issues.append(issue('STOP', {'date': key[0], 'security_id': key[1]}, 'key', 'дублирующее событие рынка'))
                duplicates.add(key)
                found.pop(key, None)
                continue
            ref = {'date': key[0], 'security_id': key[1]}
            item = {'date': key[0], 'security_id': key[1], 'source': source, 'rate': None,
                    'scheduled_date': None, 'rate_status': 'COMPLETE', 'schedule_status': 'COMPLETE'}
            try:
                item['rate'] = amount(row.get('per_share_usd'), ref, 'per_share_usd')
            except Problem as error:
                issues.append(error.detail)
                item['rate_status'] = error.detail['status']
            try:
                scheduled = iso(row.get('scheduled_date'), ref, 'scheduled_date')
                if scheduled < key[0]:
                    fail('STOP', ref, 'scheduled_date', 'выплата не может предшествовать праву')
                item['scheduled_date'] = scheduled
            except Problem as error:
                issues.append(error.detail)
                item['schedule_status'] = error.detail['status']
            found[key] = item
    return found


def packet_info(root, dates, issues):
    expected = {(model, signal, dates[dates.index(signal) + 1])
                for signal in SIGNALS if signal < dates[-1] for model in MODELS}
    try:
        registry = read_csv(root, 'packets.csv')
    except Problem as error:
        issues.append(error.detail)
        return expected, {}, {}, {k: UNKNOWN for k in expected}, set()
    source_issues = {}
    raw = {}
    for name in ('orders.csv', 'fills.csv'):
        try:
            raw[name] = read_csv(root, name)
        except Problem as error:
            issues.append(error.detail)
            source_issues[name] = error.detail['status']
            raw[name] = []
    raw_orders, raw_fills = raw['orders.csv'], raw['fills.csv']

    def valid_rows(rows):
        result = []
        for row in rows:
            try:
                fill_key(row, set(dates))
                result.append(row)
            except Problem as error:
                issues.append(error.detail)
        return result

    orders, fills = valid_rows(raw_orders), valid_rows(raw_fills)

    def collect(rows, names, name):
        found, duplicates = {}, set()
        for row in rows:
            key = next(iter(packets.unique([row], names)))
            if key in found:
                duplicates.add(key)
                issues.append(issue('STOP', dict(zip(names, key)), name, 'дублирующая строка'))
            else:
                found[key] = row
        return found, duplicates

    try:
        registry_map, duplicate_packets = collect(registry, packets.PACKAGE, 'packet')
        order_map, duplicate_orders = collect(orders, packets.TRADE, 'order')
        fill_map, duplicate_fills = collect(fills, packets.TRADE, 'fill')
    except (ValueError, KeyError, TypeError) as error:
        issues.append(issue('STOP', {'file': 'packets/orders/fills'}, 'key', str(error)))
        return expected, {}, {}, {k: 'STOP' for k in expected}, set()
    initial_issue_count = len(issues)
    bad = {key: 'STOP' for key in duplicate_packets if key in expected}
    bad_keys = set(duplicate_orders) | set(duplicate_fills)
    for key in sorted(expected - registry_map.keys()):
        bad[key] = UNKNOWN
        issues.append(issue(UNKNOWN, dict(zip(packets.PACKAGE, key)), 'packet', 'ожидаемый пакет отсутствует'))
    for key in sorted(registry_map.keys() - expected):
        issues.append(issue('STOP', dict(zip(packets.PACKAGE, key)), 'packet', 'лишний пакет или сессия'))
    for key in sorted(order_map.keys() | fill_map.keys()):
        if key[:3] not in expected:
            issues.append(issue('STOP', dict(zip(packets.TRADE, key)), 'packet', 'строка вне ожидаемого расписания'))
    global_error = None
    try:
        packets.verify(registry, raw_orders, fills=raw_fills)
    except (ValueError, KeyError, TypeError) as error:
        global_error = str(error)
    for group in sorted(expected & registry_map.keys()):
        if group in bad:
            continue
        group_orders = [row for key, row in order_map.items() if key[:3] == group]
        group_fills = [row for key, row in fill_map.items() if key[:3] == group]
        try:
            packets.verify([registry_map[group]], group_orders)
        except (ValueError, KeyError, TypeError) as error:
            bad[group] = source_issues.get('orders.csv', 'STOP')
            issues.append(issue(bad[group], dict(zip(packets.PACKAGE, group)), 'packet', str(error)))
            continue
        try:
            packets.verify([registry_map[group]], group_orders, fills=group_fills)
        except (ValueError, KeyError, TypeError) as error:
            order_keys, fill_keys = set(packets.unique(group_orders)), set(packets.unique(group_fills))
            for key in sorted(order_keys - fill_keys):
                bad_keys.add(key)
                issues.append(issue(UNKNOWN, dict(zip(packets.TRADE, key)), 'fill', 'исход отсутствует'))
            for key in sorted(fill_keys - order_keys):
                issues.append(issue('STOP', dict(zip(packets.TRADE, key)), 'fill', 'исход без подтвержденной подачи'))
            if order_keys == fill_keys:
                bad[group] = 'STOP'
                issues.append(issue('STOP', dict(zip(packets.PACKAGE, group)), 'packet', str(error)))
    if global_error is not None and len(issues) == initial_issue_count and not bad_keys and not bad:
        issues.append(issue('STOP', {'file': 'packets.csv'}, 'verify', global_error))
    return expected, order_map, fill_map, bad, bad_keys


def order_check(row, position):
    key = {name: row[name] for name in packets.TRADE}
    held = amount(row['held_at_signal'], key, 'held_at_signal')
    signed = amount(row['signed_order'], key, 'signed_order', signed=True)
    mark = amount(row['signal_mark_usd'], key, 'signal_mark_usd')
    limit = amount(row['order_limit_usd'], key, 'order_limit_usd')
    if held.denominator != 1 or signed.denominator != 1 or signed == 0:
        fail('STOP', key, 'signed_order', 'целая ненулевая подача и целый остаток обязательны')
    if position is None:
        fail(UNKNOWN, key, 'held_at_signal', 'позиция на сигнале не подтверждена')
    if held != position:
        fail('STOP', key, 'held_at_signal', 'подача противоречит восстановленной позиции')
    if signed < 0 and -signed > held:
        fail('STOP', key, 'signed_order', 'продажа превышает остаток')
    if mark <= 0 or limit <= 0:
        fail('STOP', key, 'price', 'отметка и лимит должны быть положительными')
    expected = Fraction((105 * mark) // 1, 100) if signed > 0 else Fraction(-((-95 * mark) // 1), 100)
    if limit != expected:
        fail('STOP', key, 'order_limit_usd', 'лимит не соответствует отметке и стороне')
    return signed, limit


def fill_check(row, order):
    key = {name: row[name] for name in packets.TRADE}
    quantity = amount(row['archived_fill'], key, 'archived_fill', signed=True)
    if quantity.denominator != 1 or quantity not in (0, order[0]):
        fail('STOP', key, 'archived_fill', 'допустимы полный исход заявки или явный отказ')
    if not quantity:
        if row['fill_price_usd'] != '':
            fail('STOP', key, 'fill_price_usd', 'цена отказа должна быть пустой')
    else:
        price = amount(row['fill_price_usd'], key, 'fill_price_usd')
        if price <= 0 or (quantity > 0 and price > order[1]) or (quantity < 0 and price < order[1]):
            fail('STOP', key, 'fill_price_usd', 'цена исполнения вне лимита')
    return int(quantity)


def compute(root):
    issues = []
    dates = calendar_info(read_csv(root, 'calendar.csv'))
    expected, orders, fills, bad_packets, bad_keys = packet_info(root, dates, issues)
    sources = []
    for signal in SIGNALS:
        if signal < dates[-1]:
            source = 'market/' + signal + '/events.csv'
            try:
                sources.append((source, read_csv(root, source)))
            except Problem as error:
                issues.append(error.detail)
    market = market_info(sources, dates, issues)
    by_date = {}
    for event in market.values():
        by_date.setdefault(event['date'], []).append(event)
    previous = {dates[i]: dates[i - 1] for i in range(1, len(dates))}
    positions, order_state = {}, {}
    lost_books = set()
    events, diagnostics, open_rights = [], [], []
    for current in dates:
        for entry in sorted(by_date.get(current, []), key=lambda x: x['security_id']):
            security = entry['security_id']
            for model in MODELS:
                held = None if model in lost_books else positions.get((model, security), 0)
                basis = 'INITIAL_ZERO_AND_VERIFIED_PACKETS' if held is not None else UNKNOWN
                rate, scheduled = entry['rate'], entry['scheduled_date']
                value = held * rate if held is not None and rate is not None else None
                status, reason = 'COMPLETE', 'KNOWN_RIGHT_FROM_GIVEN_INPUTS'
                if held is None:
                    status, reason = UNKNOWN, 'POSITION_DEPENDS_ON_UNVERIFIED_OR_UNKNOWN_EXECUTION'
                elif entry['rate_status'] != 'COMPLETE':
                    status, reason = entry['rate_status'], 'RATE_NOT_ACCEPTED'
                elif entry['schedule_status'] != 'COMPLETE':
                    status, reason = entry['schedule_status'], 'SCHEDULE_NOT_ACCEPTED'
                if value is not None:
                    events.append({'model': model, 'date': current, 'security_id': security,
                                   'type': 'dividend_entitlement', 'origin': current, 'amount_usd': exact(value)})
                if value is not None and scheduled is not None and scheduled <= dates[-1]:
                    events.append({'model': model, 'date': scheduled, 'security_id': security,
                                   'type': 'dividend_payment', 'origin': current, 'amount_usd': exact(value)})
                    payment_status = 'CONDITIONAL_PAYMENT_IN_WINDOW'
                elif scheduled is None or value is None:
                    payment_status = UNKNOWN
                else:
                    payment_status = 'OPEN_AFTER_WINDOW'
                    open_rights.append({'model': model, 'security_id': security, 'origin': current,
                                        'scheduled_date': scheduled, 'held_shares': str(held),
                                        'per_share_usd': exact(rate), 'amount_usd': exact(value),
                                        'basis_status': basis, 'status': 'COMPLETE'})
                diagnostics.append({'model': model, 'security_id': security, 'origin': current,
                                    'previous_close': previous[current], 'held_shares': str(held) if held is not None else UNKNOWN,
                                    'per_share_usd': exact(rate), 'scheduled_date': scheduled if scheduled is not None else UNKNOWN,
                                    'amount_usd': exact(value), 'payment_status': payment_status, 'basis_status': basis,
                                    'status': status, 'reason': reason})
        for group in sorted(g for g in expected if g[2] == current):
            model = group[0]
            if group in bad_packets:
                lost_books.add(model)
                continue
            for key in sorted(orders):
                if key[:3] != group:
                    continue
                poskey = (model, key[3])
                if model in lost_books:
                    continue
                if key in bad_keys:
                    positions[poskey] = None
                    continue
                try:
                    if key not in order_state or order_state[key] is None:
                        fail(UNKNOWN, dict(zip(packets.TRADE, key)), 'order', 'подача не подтверждена')
                    quantity = fill_check(fills[key], order_state[key])
                    old = positions.get(poskey, 0)
                    if old is None:
                        continue
                    if old + quantity < 0:
                        fail('STOP', dict(zip(packets.TRADE, key)), 'held_shares', 'остаток после исполнения отрицателен')
                    positions[poskey] = old + quantity
                except Problem as error:
                    issues.append(error.detail)
                    positions[poskey] = None
        for key, row in sorted(orders.items()):
            if key[1] != current or key[:3] in bad_packets:
                continue
            poskey = (key[0], key[3])
            position = None if key[0] in lost_books else positions.get(poskey, 0)
            try:
                order_state[key] = order_check(row, position)
            except Problem as error:
                issues.append(error.detail)
                order_state[key] = None
    events.sort(key=lambda row: (row['date'], 0 if row['type'] == 'dividend_entitlement' else 1,
                                 row['model'], row['security_id'], row['origin']))
    diagnostics.sort(key=lambda row: (row['origin'], row['model'], row['security_id']))
    open_rights.sort(key=lambda row: (row['origin'], row['model'], row['security_id']))
    event_keys = [(r['model'], r['date'], r['security_id'], r['type'], r['origin']) for r in events]
    if len(event_keys) != len(set(event_keys)):
        issues.append(issue('STOP', {'file': 'events.csv'}, 'key', 'дублирующий выходной ключ'))
    result_status = 'STOP' if any(r['status'] == 'STOP' for r in issues) else UNKNOWN if issues else 'PASS'
    totals = {}
    for model in MODELS:
        owned = [r for r in open_rights if r['model'] == model]
        uncertain = sum(r['status'] != 'COMPLETE' for r in diagnostics if r['model'] == model)
        totals[model] = {'known_open_rights': len(owned), 'known_unpaid_usd': exact(sum((Fraction(r['amount_usd']) for r in owned), Fraction(0))),
                         'unknown_rights': uncertain, 'status': 'COMPLETE' if not issues and not uncertain else 'PARTIAL'}
    summary = {'status': result_status, 'cutoff': dates[-1], 'calendar_sessions': len(dates),
               'initial_date': START, 'initial_positions': {model: 'ALL_SECURITIES_ZERO' for model in MODELS},
               'packet_coverage': 'VERIFIED_AGAINST_PROVIDED_REGISTRY' if not bad_packets and not bad_keys
                                  and not any(x['field'] in ('packet', 'fill', 'order', 'verify') for x in issues) else UNKNOWN,
               'expected_packets': len(expected), 'fill_keys_count': len(fills),
               'packet_registry_origin': 'INDEPENDENT_PREPARER_ATTESTATION_REQUIRED',
               'fill_values_origin': 'PROVIDED_INPUT_VALUES_NOT_INDEPENDENTLY_AUTHENTICATED_BY_RUN',
               'event_source_completeness': UNKNOWN, 'actual_account_credit': UNKNOWN,
               'entitlements_known': sum(r['type'] == 'dividend_entitlement' for r in events),
               'payments_known': sum(r['type'] == 'dividend_payment' for r in events),
               'zero_amount_events_known': sum(Fraction(r['amount_usd']) == 0 for r in events),
               'open_rights_known': len(open_rights), 'books': totals,
               'first_issue': issues[0] if issues else None, 'issues': issues}
    return events, diagnostics, open_rights, summary


def fatal_result(error):
    summary = {'status': error.detail['status'], 'cutoff': UNKNOWN,
               'initial_date': START, 'initial_positions': {model: 'ALL_SECURITIES_ZERO' for model in MODELS},
               'fill_key_coverage': UNKNOWN, 'event_source_completeness': UNKNOWN,
               'actual_account_credit': UNKNOWN, 'entitlements_known': 0, 'payments_known': 0,
               'zero_amount_events_known': 0, 'open_rights_known': 0, 'books': {},
               'first_issue': error.detail, 'issues': [error.detail]}
    return [], [], [], summary


def write_outputs(output, events, diagnostics, open_rights, summary):
    if output.exists() or output.is_symlink():
        fail('STOP', {'path': str(output)}, 'output', 'папка выхода уже существует')
    complete = summary['status'] == 'PASS'
    event_name = 'events.csv' if complete else 'partial_events.csv'
    artifacts = {
        'rights_diagnostics.csv': csv_bytes(DIAGNOSTIC_FIELDS, diagnostics),
        'open_rights.csv' if complete else 'partial_open_rights.csv': csv_bytes(OPEN_FIELDS, open_rights),
        'summary.json': (json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8'),
    }
    staging = None
    try:
        staging = Path(tempfile.mkdtemp(prefix='.' + output.name + '.', dir=output.parent))
        for name, payload in artifacts.items():
            (staging / name).write_bytes(payload)
        (staging / event_name).write_bytes(csv_bytes(EVENT_FIELDS, events))
        if output.exists() or output.is_symlink():
            fail('STOP', {'path': str(output)}, 'output', 'папка выхода уже существует')
        staging.rename(output)
    except Problem:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        raise
    except OSError as error:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        failed = {'status': 'STOP', 'key': {'path': str(output)}, 'field': 'output',
                  'reason': 'не удалось записать или опубликовать результат: ' + type(error).__name__}
        try:
            output.mkdir()
            (output / 'summary.json').write_text(json.dumps(failed, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
        except OSError:
            pass
        fail('STOP', {'path': str(output)}, 'output', failed['reason'])


def main():
    if len(sys.argv) != 3:
        fail('STOP', {}, 'arguments', 'нужны путь к входам и путь к новой папке выхода')
    root, output = Path(sys.argv[1]), Path(sys.argv[2])
    if output.exists() or output.is_symlink():
        fail('STOP', {'path': str(output)}, 'output', 'папка выхода уже существует')
    try:
        events, diagnostics, open_rights, summary = compute(root)
    except Problem as error:
        events, diagnostics, open_rights, summary = fatal_result(error)
    write_outputs(output, events, diagnostics, open_rights, summary)
    stream = sys.stdout if summary['status'] == 'PASS' else sys.stderr
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True), file=stream)
    if summary['status'] != 'PASS':
        sys.exit(2)


if __name__ == '__main__':
    try:
        main()
    except Problem as error:
        print(json.dumps(error.detail, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
