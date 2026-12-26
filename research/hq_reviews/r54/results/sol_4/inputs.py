"""Прием четырех закрепленных таблиц собственной роли R54"""

import csv
import hashlib
import io
from pathlib import Path

from .bridge import MAX_TICK, SCOPE, selected_versions
from .trade_math import BUY_PER_CENT, MODELS, fill_at


BASE = '66bbe6a432e4d31c155669e1b73d6e2ecda2b981'
REL = 'research/hq_reviews/r54/inputs'
PINS = {
    'universe.csv': '5530e569ca20dea3b3a307292a0be958a49c3bb5c8d293cde5f79ac0106b73b2',
    'versions.csv': 'bcd8a5749c2d2ae94742e9c03dba357ca34ed671c5db633bf56d5fd9661eb53a',
    'packets.csv': 'cf74f8a2d1ba21e25ea761c2323bf34c7aae8139344a2f9abf6486ae6071b28e',
    'cash.csv': 'b2b60da738904478019776d5de9982148b31d2aa0ed960d57d8fed7765395060',
}
PACKET_FIELDS = ('model', 'security_id', 'held', 'change', 'limit_cents', 'required_exit', 'scope')
CASH_FIELDS = ('model', 'cash_micro', 'reserve_micro', 'scope')


class Stop(ValueError):
    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = {} if key is None else key


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def integer(text, key):
    try:
        if not isinstance(text, str) or not text.isascii():
            raise ValueError('not ASCII')
        value = int(text)
    except ValueError as error:
        raise Stop('invalid packet integer', key) from error
    require(str(value) == text, 'invalid packet integer', key)
    return value


class Sources:
    def __init__(self, repository):
        self.folder = Path(repository).resolve() / REL
        self.hashes: dict[str, str] = {}

    def pinned(self, name):
        key = {'path': f'{REL}/{name}'}
        require(name in PINS, 'path outside pinned Sol 4 inputs', key)
        path = self.folder / name
        try:
            require(path.resolve() == path, 'pinned input follows a symlink', key)
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise Stop('pinned input unavailable', key) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[name], 'pinned input SHA mismatch', key)
        self.hashes[key['path']] = digest
        return raw

    def table(self, name, fields):
        key = {'path': f'{REL}/{name}'}
        try:
            reader = csv.DictReader(io.StringIO(self.pinned(name).decode('utf-8-sig'), newline=''), strict=True)
            require(tuple(reader.fieldnames or ()) == fields, 'unexpected CSV header', key)
            rows = list(reader)
        except (UnicodeError, csv.Error) as error:
            raise Stop('invalid input CSV', key) from error
        require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                'invalid row width', key)
        return rows


def parse_packets(rows):
    by_key = {}
    for row in rows:
        model, sid = row['model'], row['security_id']
        key = {'model': model, 'security_id': sid}
        identity = model, sid
        require(model in MODELS and sid and identity not in by_key and row['scope'] == SCOPE,
                'invalid or duplicate fixed position', key)
        held, change = (integer(row[field], key) for field in ('held', 'change'))
        limit = integer(row['limit_cents'], key) if row['limit_cents'] else None
        require(held >= 0 and held + change >= 0 and row['required_exit'] in ('YES', 'NO'),
                'invalid position, order quantity or exit status', key)
        require((change == 0 and limit is None) or (change != 0 and limit is not None and limit > 0),
                'missing or unexpected limit', key)
        required_exit = row['required_exit'] == 'YES'
        require(not required_exit or (held > 0 and change == -held), 'exit does not close the fixed position', key)
        by_key[identity] = {**key, 'held': held, 'change': change, 'limit_cents': limit, 'required_exit': required_exit}
    require(len(by_key) == 59 and sum(row['change'] != 0 for row in by_key.values()) == 41,
            'position or order coverage differs from R54')
    return sorted(by_key.values(), key=lambda row: (MODELS.index(row['model']), row['security_id']))


def parse_cash(rows, packets):
    result = {}
    for row in rows:
        model = row['model']
        key = {'model': model}
        require(model in MODELS and model not in result and row['scope'] == SCOPE, 'invalid or duplicate cash row', key)
        cash, reserve = (integer(row[field], key) for field in ('cash_micro', 'reserve_micro'))
        expected = 0
        for position in packets:
            limit = position['limit_cents']
            if position['model'] == model and position['change'] > 0 and limit is not None:
                expected += position['change'] * limit * BUY_PER_CENT
        require(cash >= reserve == expected >= 0, 'cash or full buy reserve does not reconcile', key)
        result[model] = {'cash_micro': cash, 'reserve_micro': reserve}
    require(set(result) == set(MODELS), 'cash is missing for a book')
    return result


def read_prices(sources):
    for name in ('universe.csv', 'versions.csv'):
        sources.pinned(name)
    records = {tick: selected_versions(sources.folder, tick) for tick in range(MAX_TICK + 1)}
    by_tick = {tick: {sid: value['cents'] for sid, value in day.items()} for tick, day in records.items()}
    for tick in range(1, MAX_TICK + 1):
        changed = [sid for sid, row in records[tick].items() if row != records[tick-1][sid]]
        require(len(changed) == 1 and records[tick][changed[0]]['available_tick'] == tick,
                'not exactly one admitted correction at this tick', {'tick': tick})
    return records, by_tick


def read_inputs(sources):
    records, prices = read_prices(sources)
    packets = parse_packets(sources.table('packets.csv', PACKET_FIELDS))
    cash = parse_cash(sources.table('cash.csv', CASH_FIELDS), packets)
    needed = {row['security_id'] for row in packets if row['held'] or row['change']}
    require(needed == set(prices[0]), 'price cases do not cover the union of positions needing prices')
    for row in packets:
        if row['change']:
            sid = row['security_id']
            key = {'model': row['model'], 'security_id': sid}
            direction = 1 if row['change'] > 0 else -1
            base = fill_at(row, prices[0][sid])
            require(base['signed_qty'] == row['change'] and prices[MAX_TICK][sid] == row['limit_cents'] + direction,
                    'initial trade or one-cent stress differs from protocol', key)
    return records, prices, packets, cash
