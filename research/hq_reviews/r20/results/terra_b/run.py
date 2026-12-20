#!/usr/bin/env python3
"""Условные дивидендные права и выплаты из трех переданных CSV"""
import csv
from datetime import date
from fractions import Fraction
import io
import json
from pathlib import Path
import shutil
import sys

HEADERS = {
    'calendar.csv': ('date',),
    'rights.csv': ('model', 'date', 'security_id', 'per_share_usd', 'scheduled_date'),
    'overnight.csv': ('model', 'date', 'security_id', 'previous_close', 'held'),
}
OUTPUT_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')


class Rejected(Exception):
    def __init__(self, status, key, field, reason):
        super().__init__(reason)
        self.detail = {'status': status, 'key': key, 'field': field, 'reason': reason}


def reject(status, key, field, reason):
    raise Rejected(status, key, field, reason)


def key_dict(key):
    return {'model': key[0], 'date': key[1], 'security_id': key[2]}


def identifier(value, key, field):
    if value is None or value == '' or value == 'UNKNOWN':
        reject('UNKNOWN', key, field, 'обязательное значение отсутствует')
    if value != value.strip():
        reject('STOP', key, field, 'пробелы в ключе')
    return value


def iso(value, key, field):
    value = identifier(value, key, field)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        reject('STOP', key, field, 'ожидалась дата ISO')
    if parsed.isoformat() != value:
        reject('STOP', key, field, 'ожидалась дата ISO YYYY-MM-DD')
    return value


def rational(value, key, field):
    if value is None or value.strip() in ('', 'UNKNOWN'):
        reject('UNKNOWN', key, field, 'числовое значение отсутствует')
    try:
        result = Fraction(value.strip())
    except (ValueError, ZeroDivisionError, OverflowError):
        reject('STOP', key, field, 'ожидалось точное десятичное число или дробь p/q')
    if result < 0:
        reject('STOP', key, field, 'значение не может быть отрицательным')
    return result


def money(value):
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


def read_input(folder, filename):
    path = folder / filename
    try:
        resolved = path.resolve(strict=True)
        if resolved.parent != folder.resolve(strict=True) or resolved.name != filename:
            reject('STOP', {'file': filename}, 'path', 'разрешен только одноименный вход внутри папки входов')
        with resolved.open(newline='', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file, strict=True)
            if tuple(reader.fieldnames or ()) != HEADERS[filename]:
                reject('STOP', {'file': filename}, 'header', 'неверный состав или порядок полей')
            rows = []
            for index, row in enumerate(reader, 2):
                if None in row or any(value is None for value in row.values()):
                    reject('STOP', {'file': filename, 'line': index}, 'row', 'неверное число полей')
                rows.append(row)
            return rows
    except FileNotFoundError:
        reject('UNKNOWN', {'file': filename}, 'file', 'входной файл отсутствует')
    except (OSError, UnicodeError, csv.Error, RuntimeError) as error:
        reject('STOP', {'file': filename}, 'file', 'не удалось прочитать CSV: ' + type(error).__name__)


def keyed(rows, filename):
    result = {}
    for row in rows:
        model = identifier(row.get('model'), {'file': filename}, 'model')
        event_date = iso(row.get('date'), {'file': filename, 'model': model}, 'date')
        security = identifier(row.get('security_id'), {'file': filename, 'model': model, 'date': event_date}, 'security_id')
        key = (model, event_date, security)
        if key in result:
            reject('STOP', key_dict(key), 'key', 'дублирующая строка')
        result[key] = row
    return result


def calculate(calendar_rows, rights_rows, overnight_rows):
    dates = []
    for index, row in enumerate(calendar_rows, 2):
        value = iso(row.get('date'), {'file': 'calendar.csv', 'line': index}, 'date')
        if dates and value <= dates[-1]:
            reject('STOP', {'date': value}, 'calendar', 'даты должны быть уникальны и строго возрастать')
        dates.append(value)
    if not dates:
        reject('UNKNOWN', {'file': 'calendar.csv'}, 'calendar', 'календарь пуст')
    previous = {dates[i]: dates[i - 1] for i in range(1, len(dates))}
    date_set = set(dates)
    rights = keyed(rights_rows, 'rights.csv')
    overnight = keyed(overnight_rows, 'overnight.csv')
    missing = sorted(set(rights) - set(overnight))
    if missing:
        reject('UNKNOWN', key_dict(missing[0]), 'overnight', 'нет остатка на предыдущем закрытии')
    events = []
    payment_count = 0
    for key in sorted(rights, key=lambda x: (x[1], x[0], x[2])):
        model, ex, security = key
        ref = key_dict(key)
        if ex not in date_set:
            reject('UNKNOWN', ref, 'date', 'ex отсутствует в календаре закрытий')
        if ex not in previous:
            reject('UNKNOWN', ref, 'previous_close', 'в календаре нет предыдущей сессии')
        prior = iso(overnight[key].get('previous_close'), ref, 'previous_close')
        if prior != previous[ex]:
            reject('STOP', ref, 'previous_close', 'ожидалась предыдущая сессия ' + previous[ex] + ', получена ' + prior)
        held = rational(overnight[key].get('held'), ref, 'held')
        if held.denominator != 1:
            reject('STOP', ref, 'held', 'количество акций должно быть целым')
        rate = rational(rights[key].get('per_share_usd'), ref, 'per_share_usd')
        payable = iso(rights[key].get('scheduled_date'), ref, 'scheduled_date')
        if payable < ex:
            reject('STOP', ref, 'scheduled_date', 'выплата не может предшествовать возникновению права')
        amount = money(held * rate)
        events.append({'model': model, 'date': ex, 'security_id': security,
                       'type': 'dividend_entitlement', 'origin': ex, 'amount_usd': amount})
        if payable <= dates[-1]:
            events.append({'model': model, 'date': payable, 'security_id': security,
                           'type': 'dividend_payment', 'origin': ex, 'amount_usd': amount})
            payment_count += 1
    events.sort(key=lambda row: (row['date'], 0 if row['type'] == 'dividend_entitlement' else 1,
                                 row['model'], row['security_id'], row['origin']))
    keys = [(row['model'], row['date'], row['security_id'], row['type'], row['origin']) for row in events]
    if len(keys) != len(set(keys)):
        reject('STOP', {'file': 'expected_events.csv'}, 'key', 'дублирующий выходной ключ')
    return events, {'status': 'PASS', 'entitlements': len(rights), 'payments': payment_count,
                    'pending_rights': len(rights) - payment_count, 'account_credit': 'UNKNOWN'}


def emit_csv(events):
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=OUTPUT_FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(events)
    return buffer.getvalue().encode('utf-8')


def run(input_dir, output_dir):
    if output_dir.exists() or output_dir.is_symlink():
        reject('STOP', {'path': str(output_dir)}, 'output', 'папка выхода уже существует')
    calendar_rows = read_input(input_dir, 'calendar.csv')
    rights_rows = read_input(input_dir, 'rights.csv')
    overnight_rows = read_input(input_dir, 'overnight.csv')
    events, summary = calculate(calendar_rows, rights_rows, overnight_rows)
    payload = emit_csv(events)
    try:
        output_dir.mkdir()
    except OSError as error:
        reject('STOP', {'path': str(output_dir)}, 'output', 'невозможно создать папку: ' + type(error).__name__)
    try:
        (output_dir / 'expected_events.csv').write_bytes(payload)
    except OSError as error:
        try:
            shutil.rmtree(output_dir)
        except OSError:
            pass
        reject('STOP', {'path': str(output_dir)}, 'output', 'не удалось записать результат: ' + type(error).__name__)
    return summary


def main():
    if len(sys.argv) != 3:
        reject('STOP', {}, 'arguments', 'нужны путь к входам и путь к новой папке выхода')
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Rejected as error:
        print(json.dumps(error.detail, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
