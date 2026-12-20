"""Извлекать только CUSIP, эмитента и класс из квартального списка SEC."""

import argparse
import csv
import hashlib
import io
import re
from pathlib import Path

VALID_PERIODS = {'2021-Q1', '2021-Q3'}
QUEUE_SHA256 = '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2'
SOURCE_SHA256 = {'2021-Q1': 'b70757dff81368efc6f47140c1f2aaff91778f6433a1108d0d91f557da6044e4',
                 '2021-Q3': 'b20e5584d248cc75258482ae89fc42f06eb16654cf27960bfd755a87bc1edf7e'}
LATE_YEAR = re.compile(r'(?<!\d)(?:20(?:2[2-9]|[3-9]\d)(?:\d{4})?|(?:0?[1-9]|1[0-2])[/.-](?:0?[1-9]|[12]\d|3[01])[/.-](?:2[2-9]|[3-9]\d))(?!\d)')
CLASS = re.compile(r'^(?:COM(?: NEW)?|CL [A-Z])$')


def _filter_rows(raw, ids, period):
    """Низкоуровневый разбор после проверки хешей или на искусственных строках."""
    if period not in VALID_PERIODS:
        raise ValueError('период вне разрешенных кварталов')
    if not ids or any(not re.fullmatch(r'[A-Z0-9]{9}', value) for value in ids):
        raise ValueError('неверный список CUSIP')
    selected, discarded = {}, 0
    for number, line in enumerate(raw.decode('utf-8', errors='strict').splitlines(), 1):
        cusip = line[:9]
        if cusip not in ids:
            discarded += 1
            continue
        if len(line) < 70 or line[9] != '*' or LATE_YEAR.search(line):
            discarded += 1
            continue
        issuer = ' '.join(line[10:40].split())
        issue_class = ' '.join(line[40:70].split())
        if not issuer or not CLASS.fullmatch(issue_class):
            discarded += 1
            continue
        if cusip in selected:
            raise ValueError('в источнике неоднозначный CUSIP')
        selected[cusip] = {'cusip': cusip, 'issuer': issuer, 'class': issue_class,
                           'period': period, 'line': str(number)}
    return selected, discarded


def validate_source(raw, period):
    if period not in SOURCE_SHA256 or hashlib.sha256(raw).hexdigest() != SOURCE_SHA256[period]:
        raise ValueError('не совпал SHA-256 источника или период')


def extract_validated(raw, queue_raw, period):
    if hashlib.sha256(queue_raw).hexdigest() != QUEUE_SHA256:
        raise ValueError('не совпал SHA-256 очереди')
    validate_source(raw, period)
    queue = list(csv.DictReader(io.StringIO(queue_raw.decode('utf-8'))))
    rows = [r for r in queue if r['year'] == '2021']
    ids = {r['security_id'].removeprefix('CUSIP.') for r in rows}
    if len(queue) != 108 or len(rows) != 103 or len(ids) != 27:
        raise ValueError('не совпало покрытие очереди')
    return _filter_rows(raw, ids, period)


def synthetic_test():
    def row(cusip, issuer, kind, tail=''):
        return f'{cusip}*{issuer:<30}{kind:<30}{tail}'
    lines = [row('00206R102', 'AT&T INC', 'COM'),
             row('000000000', 'OTHER', 'COM'),
             row('00206R102', 'AT&T INC', 'BOND 2026'),
             row('00206R102', 'AT&T INC', 'COM', 'DATE 2022'),
             row('00206R102', 'TEST 20220102', 'COM'),
             row('00206R102', 'AT&T INC', 'COM', 'AS OF 01/02/22'),
             'unstructured text']
    found, discarded = _filter_rows(('\n'.join(lines) + '\n').encode(), {'00206R102'}, '2021-Q1')
    if set(found) != {'00206R102'} or found['00206R102']['class'] != 'COM' or discarded != 6:
        raise AssertionError('фильтр не ограничил идентификатор, событие и дату')
    try:
        _filter_rows(lines[0].encode(), {'00206R102'}, '2022-Q1')
    except ValueError:
        pass
    else:
        raise AssertionError('поздний период принят')
    try:
        validate_source(b'AS OF 2022-Q1\n' + lines[0].encode(), '2021-Q1')
    except ValueError:
        pass
    else:
        raise AssertionError('неверная версия источника принята')
    try:
        extract_validated(lines[0].encode(), b'wrong queue', '2021-Q1')
    except ValueError:
        pass
    else:
        raise AssertionError('неверные входы приняты')
    print('PASS: одна целевая строка, шесть отброшены, поздний период и неверные входы отклонены')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
