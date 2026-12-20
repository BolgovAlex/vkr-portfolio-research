#!/usr/bin/env python3
"""Условные права из начального нуля и заданной ленты исполнений"""
import csv
from datetime import date
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import sys

MODELS = ('H', 'B', 'M')
START = '2019-12-31'
CUTS = {
    '2020-01-31': {'days': 22, 'calendar': '3d60302caeee5b690104ed4fa32b63092fbcc56a7c7ddc87ffd630e66f1333fb',
                   'fills': 30, 'composition': '65a0703711ca7a0e4fb1b5ec5cec9835b748d3033815bfdfeadd1a3e884e89a8'},
    '2020-02-03': {'days': 23, 'calendar': '04220ab88ca13e334abfafd1a1ef7c382acb41c5c734ad8ddadf303cffadef23',
                   'fills': 67, 'composition': 'b31c7701766dbf7681abe44764bba9c306ea288db2379e05716395a5f952cacd'},
}
HEADERS = {
    'calendar.csv': ('date',),
    'archive_fills.csv': ('model', 'signal', 'execution', 'security_id', 'archived_fill', 'fill_price_usd'),
    'market/2019-12-31/events.csv': ('date', 'security_id', 'per_share_usd', 'scheduled_date'),
    'market/2020-01-31/events.csv': ('date', 'security_id', 'per_share_usd', 'scheduled_date'),
}
EVENT_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')
DIAGNOSTIC_FIELDS = ('model', 'security_id', 'origin', 'previous_close', 'held_shares', 'per_share_usd',
                     'scheduled_date', 'amount_usd', 'payment_status', 'basis_status', 'status', 'reason')
OPEN_FIELDS = ('model', 'security_id', 'origin', 'scheduled_date', 'held_shares', 'per_share_usd',
               'amount_usd', 'basis_status', 'status')
UNKNOWN = 'UNKNOWN'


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


def fingerprint(value):
    payload = (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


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
    if not dates or dates[0] != START or dates[-1] not in CUTS:
        fail(UNKNOWN, {'file': 'calendar.csv'}, 'scope', 'подтверждены только два закрепленных окна')
    cut = CUTS[dates[-1]]
    if len(dates) != cut['days'] or fingerprint(dates) != cut['calendar']:
        fail(UNKNOWN, {'file': 'calendar.csv', 'through': dates[-1]}, 'calendar_composition', 'состав сессий не совпадает с закрепленным окном')
    return dates


def fill_key(row, calendar_set):
    model = text(row.get('model'), {'file': 'archive_fills.csv'}, 'model')
    if model not in MODELS:
        fail('STOP', {'model': model}, 'model', 'неизвестная книга')
    signal = iso(row.get('signal'), {'model': model}, 'signal')
    execution = iso(row.get('execution'), {'model': model, 'signal': signal}, 'execution')
    security = text(row.get('security_id'), {'model': model, 'signal': signal, 'execution': execution}, 'security_id')
    key = {'model': model, 'signal': signal, 'execution': execution, 'security_id': security}
    if signal not in calendar_set or execution not in calendar_set or signal >= execution:
        fail('STOP', key, 'execution', 'сигнал и исполнение должны быть сессиями, исполнение позже сигнала')
    return model, signal, execution, security


def fill_info(rows, dates):
    mapping = {}
    for row in rows:
        key = fill_key(row, set(dates))
        if key in mapping:
            fail('STOP', {'model': key[0], 'signal': key[1], 'execution': key[2], 'security_id': key[3]}, 'key', 'дублирующее исполнение')
        mapping[key] = row
    cut = CUTS[dates[-1]]
    keys = sorted(mapping)
    actual = fingerprint(keys)
    matched = len(keys) == cut['fills'] and actual == cut['composition']
    return mapping, matched, actual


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


def compute(root):
    issues = []
    dates = calendar_info(read_csv(root, 'calendar.csv'))
    fill_error = False
    try:
        fills, composition_ok, actual_digest = fill_info(read_csv(root, 'archive_fills.csv'), dates)
    except Problem as error:
        issues.append(error.detail)
        fills, composition_ok, actual_digest = {}, False, UNKNOWN
        fill_error = True
    if not composition_ok and not fill_error:
        issues.append(issue(UNKNOWN, {'file': 'archive_fills.csv', 'through': dates[-1]}, 'fill_composition',
                            'состав ключей не совпадает с закрепленным, SHA-256 ' + actual_digest))
    market_sources = ['market/2019-12-31/events.csv']
    if dates[-1] > '2020-01-31':
        market_sources.append('market/2020-01-31/events.csv')
    sources = []
    for source in market_sources:
        try:
            sources.append((source, read_csv(root, source)))
        except Problem as error:
            issues.append(error.detail)
    market = market_info(sources, dates, issues)
    by_date = {}
    for event in market.values():
        by_date.setdefault(event['date'], []).append(event)
    fills_by_date = {}
    for key, row in fills.items():
        fills_by_date.setdefault(key[2], {}).setdefault((key[0], key[3]), []).append((key, row))
    previous = {dates[i]: dates[i - 1] for i in range(1, len(dates))}
    positions = {}
    events, diagnostics, open_rights = [], [], []
    first_session = dates[1]
    for current in dates[1:]:
        for entry in sorted(by_date.get(current, []), key=lambda x: x['security_id']):
            security = entry['security_id']
            for model in MODELS:
                position_key = (model, security)
                if composition_ok:
                    held = positions.get(position_key, 0)
                    basis = 'INITIAL_ZERO_AND_MATCHED_FILL_KEYS' if held is not None else UNKNOWN
                elif current == first_session:
                    held = 0
                    basis = 'INITIAL_ZERO_BEFORE_FIRST_EXECUTION'
                else:
                    held = None
                    basis = UNKNOWN
                rate = entry['rate']
                scheduled = entry['scheduled_date']
                value = held * rate if held is not None and rate is not None else None
                status = 'COMPLETE'
                reason = 'KNOWN_RIGHT_FROM_GIVEN_INPUTS'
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
                elif scheduled is None:
                    payment_status = UNKNOWN
                elif value is None:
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
        if composition_ok:
            for (model, security), entries in sorted(fills_by_date.get(current, {}).items()):
                values = []
                valid = True
                for key, row in entries:
                    ref = {'model': key[0], 'signal': key[1], 'execution': key[2], 'security_id': key[3]}
                    try:
                        quantity = amount(row.get('archived_fill'), ref, 'archived_fill', signed=True)
                        if quantity.denominator != 1:
                            fail('STOP', ref, 'archived_fill', 'количество исполнения должно быть целым')
                        values.append(int(quantity))
                    except Problem as error:
                        issues.append(error.detail)
                        valid = False
                position_key = (model, security)
                old = positions.get(position_key, 0)
                if not valid or old is None:
                    positions[position_key] = None
                    continue
                updated = old + sum(values)
                if updated < 0:
                    issues.append(issue('STOP', {'model': model, 'date': current, 'security_id': security},
                                        'held_shares', 'остаток после исполнений отрицателен'))
                    positions[position_key] = None
                else:
                    positions[position_key] = updated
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
               'fill_key_coverage': 'MATCHED_ARCHIVE_SCOPE' if composition_ok else UNKNOWN,
               'fill_keys_count': len(fills), 'fill_keys_sha256': actual_digest,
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
    try:
        output.mkdir()
    except OSError as error:
        fail('STOP', {'path': str(output)}, 'output', 'невозможно создать новую папку: ' + type(error).__name__)
    complete = summary['status'] == 'PASS'
    event_name = 'events.csv' if complete else 'partial_events.csv'
    artifacts = {
        'rights_diagnostics.csv': csv_bytes(DIAGNOSTIC_FIELDS, diagnostics),
        'open_rights.csv' if complete else 'partial_open_rights.csv': csv_bytes(OPEN_FIELDS, open_rights),
        'summary.json': (json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode('utf-8'),
    }
    try:
        for name, payload in artifacts.items():
            (output / name).write_bytes(payload)
        temporary = output / '.events.tmp'
        temporary.write_bytes(csv_bytes(EVENT_FIELDS, events))
        temporary.replace(output / event_name)
    except OSError as error:
        failed = {'status': 'STOP', 'key': {'path': str(output)}, 'field': 'output',
                  'reason': 'не удалось записать диагностику: ' + type(error).__name__}
        try:
            (output / 'summary.json').write_text(json.dumps(failed, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
        except OSError:
            pass
        fail('STOP', {'path': str(output)}, 'output', 'не удалось записать диагностику: ' + type(error).__name__)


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
