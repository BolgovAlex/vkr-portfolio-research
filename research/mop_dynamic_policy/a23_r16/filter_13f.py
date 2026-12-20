"""Извлекать только CUSIP, эмитента и класс из квартального списка SEC."""

import argparse
import csv
import io
import re
from pathlib import Path

VALID_PERIODS = {'2021-Q1', '2021-Q3'}
LATE_YEAR = re.compile(r'(?<!\d)20(?:2[2-9]|[3-9]\d)(?!\d)')
CLASS = re.compile(r'^(?:COM(?: NEW)?|CL [A-Z])$')


def filter_rows(raw, ids, period):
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


def synthetic_test():
    def row(cusip, issuer, kind, tail=''):
        return f'{cusip}*{issuer:<30}{kind:<30}{tail}'
    lines = [row('00206R102', 'AT&T INC', 'COM'),
             row('000000000', 'OTHER', 'COM'),
             row('00206R102', 'AT&T INC', 'BOND 2026'),
             row('00206R102', 'AT&T INC', 'COM', 'DATE 2022'),
             'unstructured text']
    found, discarded = filter_rows(('\n'.join(lines) + '\n').encode(), {'00206R102'}, '2021-Q1')
    if set(found) != {'00206R102'} or found['00206R102']['class'] != 'COM' or discarded != 4:
        raise AssertionError('фильтр не ограничил идентификатор, событие и дату')
    try:
        filter_rows(lines[0].encode(), {'00206R102'}, '2022-Q1')
    except ValueError:
        pass
    else:
        raise AssertionError('поздний период принят')
    print('PASS: одна целевая строка, четыре отброшены, поздний период отклонен')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
