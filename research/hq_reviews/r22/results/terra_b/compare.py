#!/usr/bin/env python3
"""Отдельная сверка событий и открытых прав после независимого расчета"""
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

EVENT_KEY = ('model', 'date', 'security_id', 'type', 'origin')
OPEN_KEY = ('model', 'security_id', 'origin', 'scheduled_date')


def load(path, keys, values):
    result = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream, strict=True):
            key = tuple(row[name] for name in keys)
            if key in result:
                raise ValueError('duplicate key: ' + str(key))
            result[key] = tuple(Fraction(row[name]) for name in values)
    return result


def compare(actual, reference):
    results = {}
    for name, keys, values in (
            ('events.csv', EVENT_KEY, ('amount_usd',)),
            ('open_rights.csv', OPEN_KEY, ('held_shares', 'per_share_usd', 'amount_usd'))):
        left, right = load(actual / name, keys, values), load(reference / name, keys, values)
        if left != right:
            mismatch = sorted(set(left) ^ set(right))
            changed = sorted(key for key in left.keys() & right.keys() if left[key] != right[key])
            raise ValueError(name + ': keys=' + str(mismatch[:3]) + ', values=' + str(changed[:3]))
        results[name] = {'keys': len(left), 'exact_values': True,
                         'actual_sha256': hashlib.sha256((actual / name).read_bytes()).hexdigest(),
                         'reference_sha256': hashlib.sha256((reference / name).read_bytes()).hexdigest()}
    return {'status': 'PASS', 'comparison': 'FULL_KEYS_AND_EXACT_FRACTIONS', 'files': results}


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('нужны папки результата и эталона')
        print(json.dumps(compare(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, KeyError, csv.Error, ZeroDivisionError) as error:
        print(json.dumps({'status': 'STOP', 'reason': str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
