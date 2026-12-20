#!/usr/bin/env python3
"""Подготовка только закрепленных архивных входов Terra B"""
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[5]
SOURCE_REVISION = '85e8456fc84db118d913e2a033a4f4fecaab8162'
TASK_REVISION = 'a4bf36e469be70b011ec177a6ce06bb5e0c2e7b1'
PREFIX_INDEX = 'research/hq_reviews/r20/prefix_files.csv'
MARKET_INDEX = 'research/hq_reviews/r21/market/manifest.csv'
INDEX_HASHES = {
    PREFIX_INDEX: '12e4dfccaae109b7b3b3803fecb121ae685697aa3c6ba7a9d502898364e2cebd',
    MARKET_INDEX: 'd3a61118326d6349e5ca1240b390e12dab1953bc7e309613fe4b6cb4bc5cbcd3',
}
FILES = {
    'calendar.csv': {
        'source': 'research/hq_reviews/r20/prefix/calendar.csv',
        'index': PREFIX_INDEX, 'index_key': 'calendar.csv', 'rows': 23,
        'sha256': '3329901482e94b39564da635e467bf705964768b395d37dd34abfae957018a79',
        'header': ('date',),
    },
    'archive_fills.csv': {
        'source': 'research/hq_reviews/r20/prefix/archive_fills.csv',
        'index': PREFIX_INDEX, 'index_key': 'archive_fills.csv', 'rows': 67,
        'sha256': 'bace5bcf8806b601e24b77285ef5563a476ff5f463e1985585cf31bbe2f20cf7',
        'header': ('model', 'signal', 'execution', 'security_id', 'archived_fill', 'fill_price_usd'),
    },
    'market/2019-12-31/events.csv': {
        'source': 'research/hq_reviews/r21/market/2019-12-31/events.csv',
        'index': MARKET_INDEX, 'index_key': '2019-12-31/events.csv', 'rows': 5,
        'sha256': '3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a',
        'header': ('date', 'security_id', 'per_share_usd', 'scheduled_date'),
    },
    'market/2020-01-31/events.csv': {
        'source': 'research/hq_reviews/r21/market/2020-01-31/events.csv',
        'index': MARKET_INDEX, 'index_key': '2020-01-31/events.csv', 'rows': 0,
        'sha256': '7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24',
        'header': ('date', 'security_id', 'per_share_usd', 'scheduled_date'),
    },
}


class Rejected(Exception):
    def __init__(self, status, key, field, reason, expected=None, actual=None):
        super().__init__(reason)
        self.detail = {'status': status, 'key': key, 'field': field, 'reason': reason}
        if expected is not None:
            self.detail['expected'] = expected
        if actual is not None:
            self.detail['actual'] = actual


def reject(status, name, field, reason, expected=None, actual=None):
    raise Rejected(status, {'file': name}, field, reason, expected, actual)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def pinned(root, relative, expected):
    path = root / relative
    try:
        resolved = path.resolve(strict=True)
        if resolved != root.resolve(strict=True) / relative:
            reject('STOP', relative, 'path', 'вход должен совпадать с закрепленным путем')
        raw = resolved.read_bytes()
    except FileNotFoundError:
        reject('UNKNOWN', relative, 'file', 'закрепленный файл отсутствует')
    except (OSError, RuntimeError) as error:
        reject('STOP', relative, 'file', 'не удалось прочитать файл: ' + type(error).__name__)
    actual = digest(raw)
    if actual != expected:
        reject('STOP', relative, 'sha256', 'хеш не совпал с закрепленной описью', expected, actual)
    return raw


def table(raw, relative, header):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        if tuple(reader.fieldnames or ()) != header:
            reject('STOP', relative, 'header', 'неверный состав или порядок полей')
        result = []
        for number, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                reject('STOP', relative, 'row', 'неверное число полей в строке ' + str(number))
            result.append(row)
        return result
    except (UnicodeError, csv.Error) as error:
        reject('STOP', relative, 'file', 'неверный CSV: ' + type(error).__name__)


def index_rows(raw, relative, header, key_field, required):
    found = {}
    for row in table(raw, relative, header):
        key = row[key_field]
        if key not in required:
            continue
        if key in found:
            reject('STOP', relative, 'key', 'дублирующая строка описи: ' + key)
        found[key] = row
    missing = sorted(required - set(found))
    if missing:
        reject('UNKNOWN', relative, 'key', 'в описи нет файла: ' + missing[0])
    return found


def prepare_payload(root):
    prefix_raw = pinned(root, PREFIX_INDEX, INDEX_HASHES[PREFIX_INDEX])
    market_raw = pinned(root, MARKET_INDEX, INDEX_HASHES[MARKET_INDEX])
    prefix_keys = {item['index_key'] for item in FILES.values() if item['index'] == PREFIX_INDEX}
    market_keys = {item['index_key'] for item in FILES.values() if item['index'] == MARKET_INDEX}
    prefix = index_rows(prefix_raw, PREFIX_INDEX, ('path', 'rows_or_top_keys', 'sha256'), 'path', prefix_keys)
    market = index_rows(market_raw, MARKET_INDEX, ('file', 'sha256'), 'file', market_keys)
    manifests = {PREFIX_INDEX: prefix, MARKET_INDEX: market}
    payload = {}
    receipt = {}
    for destination, pin in FILES.items():
        listed = manifests[pin['index']][pin['index_key']]
        if listed['sha256'] != pin['sha256']:
            reject('STOP', pin['index'], 'sha256', 'опись не совпала с закрепленным хешем файла', pin['sha256'], listed['sha256'])
        if pin['index'] == PREFIX_INDEX and listed['rows_or_top_keys'] != str(pin['rows']):
            reject('STOP', pin['index'], 'rows', 'опись содержит неверное число строк', str(pin['rows']), listed['rows_or_top_keys'])
        raw = pinned(root, pin['source'], pin['sha256'])
        count = len(table(raw, pin['source'], pin['header']))
        if count != pin['rows']:
            reject('STOP', pin['source'], 'rows', 'неверное число строк', pin['rows'], count)
        payload[destination] = raw
        receipt[destination] = {'source': pin['source'], 'sha256': pin['sha256'], 'rows': count}
    return payload, {'status': 'PASS', 'source_revision': SOURCE_REVISION, 'task_revision': TASK_REVISION,
                     'files': receipt, 'limit': 'MATCHES_PINNED_ARCHIVE_NOT_PROOF_OF_REAL_TRADE_OR_EVENT_COMPLETENESS'}


def prepare(destination):
    if destination.exists() or destination.is_symlink():
        reject('STOP', str(destination), 'output', 'папка выхода уже существует')
    payload, receipt = prepare_payload(ROOT)
    try:
        destination.mkdir()
    except OSError as error:
        reject('STOP', str(destination), 'output', 'не удалось создать новую папку: ' + type(error).__name__)
    try:
        for name, raw in payload.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
    except OSError as error:
        try:
            shutil.rmtree(destination)
        except OSError:
            pass
        reject('STOP', str(destination), 'output', 'не удалось сохранить входы: ' + type(error).__name__)
    return receipt


def main():
    if len(sys.argv) != 2:
        reject('STOP', 'arguments', 'arguments', 'нужен путь к новой папке входов')
    print(json.dumps(prepare(Path(sys.argv[1])), ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Rejected as error:
        print(json.dumps(error.detail, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
