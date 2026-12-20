#!/usr/bin/env python3
"""Отдельная сверка сформированных событий со штабным эталоном"""
import csv
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import sys

FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')
REFERENCE_SHA = 'eec6b048f9637fb028915e7d9a6a9076d3c970cdb52f7f4f75b1f9323bb7e009'


class Failure(Exception):
    def __init__(self, status, key, field, reason):
        super().__init__(reason)
        self.detail = {'status': status, 'key': key, 'field': field, 'reason': reason}


def table(raw, label):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), strict=True)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise Failure('STOP', {'file': label}, 'header', 'неверный состав полей')
        result = {}
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise Failure('STOP', {'file': label}, 'row', 'неверное число полей')
            key = tuple(row[name] for name in FIELDS[:-1])
            if key in result:
                raise Failure('STOP', {'file': label, 'key': key}, 'key', 'дублирующая строка')
            try:
                result[key] = Fraction(row['amount_usd'])
            except (ValueError, ZeroDivisionError, OverflowError):
                raise Failure('UNKNOWN', {'file': label, 'key': key}, 'amount_usd', 'сумма не определена')
        return result
    except (UnicodeError, csv.Error) as error:
        raise Failure('STOP', {'file': label}, 'csv', type(error).__name__)


def main():
    if len(sys.argv) != 3:
        raise Failure('STOP', {}, 'arguments', 'нужны путь к результату и путь к эталону')
    actual_path, reference_path = (Path(value) for value in sys.argv[1:])
    try:
        actual_raw = actual_path.read_bytes()
    except OSError:
        raise Failure('UNKNOWN', {'file': str(actual_path)}, 'file', 'нет сформированного результата')
    actual = table(actual_raw, 'actual')
    try:
        reference_raw = reference_path.read_bytes()
    except OSError:
        raise Failure('UNKNOWN', {'file': str(reference_path)}, 'file', 'нет эталона для отдельной сверки')
    ref_sha = hashlib.sha256(reference_raw).hexdigest()
    if ref_sha != REFERENCE_SHA:
        raise Failure('STOP', {'file': str(reference_path)}, 'sha256', 'эталон не совпал с опубликованной ревизией')
    reference = table(reference_raw, 'reference')
    if set(actual) != set(reference):
        first = sorted(set(actual) ^ set(reference))[0]
        raise Failure('STOP', {'key': first}, 'key', 'состав ключей различается')
    for key in sorted(reference):
        if actual[key] != reference[key]:
            raise Failure('STOP', {'key': key}, 'amount_usd', 'числовое значение различается')
    print(json.dumps({'status': 'PASS', 'keys_compared': len(reference), 'reference_sha256': ref_sha,
                      'actual_sha256': hashlib.sha256(actual_raw).hexdigest(),
                      'byte_equal': actual_raw == reference_raw, 'comparison': 'FULL_KEY_AND_EXACT_FRACTION'},
                     ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Failure as error:
        print(json.dumps(error.detail, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
