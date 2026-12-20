#!/usr/bin/env python3
"""Подготовить физический префикс до 31.01 из проверенных архивных входов"""
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import sys

CUTOFF = date.fromisoformat('2020-01-31')
TABLES = {'calendar.csv': 'date', 'archive_fills.csv': 'execution'}
FIRST = 'market/2019-12-31/events.csv'


def prepare(source, target):
    if target.exists() or target.is_symlink():
        raise ValueError('папка выхода уже существует')
    target.mkdir()
    try:
        receipt = {}
        for name, date_field in TABLES.items():
            with (source / name).open(encoding='utf-8-sig', newline='') as stream:
                reader = csv.DictReader(stream, strict=True)
                fields = reader.fieldnames
                if not fields or date_field not in fields:
                    raise ValueError('нет поля даты: ' + name)
                rows = []
                for number, row in enumerate(reader, 2):
                    if None in row or any(value is None for value in row.values()):
                        raise ValueError('неверное число полей в строке ' + str(number) + ': ' + name)
                    if date.fromisoformat(row[date_field]) <= CUTOFF:
                        rows.append(row)
            with (target / name).open('w', encoding='utf-8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
            receipt[name] = {'rows': len(rows), 'sha256': hashlib.sha256((target / name).read_bytes()).hexdigest()}
        event_path = target / FIRST
        event_path.parent.mkdir(parents=True)
        shutil.copyfile(source / FIRST, event_path)
        receipt[FIRST] = {'sha256': hashlib.sha256(event_path.read_bytes()).hexdigest()}
        return {'status': 'PASS', 'cutoff': CUTOFF.isoformat(), 'files': receipt,
                'second_market_slice': 'NOT_PRESENT',
                'limit': 'SOURCE_AUTHENTICATION_IS_THE_CALLERS_RESPONSIBILITY'}
    except Exception:
        shutil.rmtree(target)
        raise


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('нужны папка входов и новая папка префикса')
        print(json.dumps(prepare(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, csv.Error, KeyError) as error:
        print(json.dumps({'status': 'STOP', 'reason': str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
