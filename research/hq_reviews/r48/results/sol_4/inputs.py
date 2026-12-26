"""Закрепленные данные для проверки кассы до второго пакета R48"""

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


BASE = 'ca5ac0e56a2023ce1b0ca755718ae16f2cc1a8dc'
SCOPE = 'FIXED_R21_SIZE'
MODELS = ('H', 'B', 'M')
PAYOUTS = ('PLAN', 'DELAY_ALL')
MICRO = 1_000_000
TICK_WITH_FEE = 10_003
START_MICRO = 100_000 * MICRO
ROOT = 'research/hq_reviews/r48'
KIT = f'{ROOT}/inputs/kit.csv'
SHOCKS = f'{ROOT}/inputs/shocks.csv'
BUYS = f'{ROOT}/inputs/buys.csv'
HEADROOM = f'{ROOT}/inputs/headroom.csv'
ALLOCATE = f'{ROOT}/allocate.py'
PINS = {
    KIT: '5efb592a71c1e0a916aa724728b8dc176a7eb7ff6cb15d92c3ef9d31b32e2a8e',
    SHOCKS: '4f9148e1d90ea61cb69306a58a345ce5a25337d46ecc556c1cd842df534a3e85',
    BUYS: '5c97773ee7a60820108a0067fd2c40c239441bf18cc8284e4fbe4f7e9e463c21',
    HEADROOM: '73413ff08edd71d38c156d7e789e3996a98a03ca3137eeb2baeb481e3257b9db',
    ALLOCATE: 'e4335f7c0915145beec1b7b8f9b3841edb1e99aa42e87d597e525e74c4daa305',
}
SHOCK_FIELDS = ('bit', 'security_id', 'archive_cents', 'limit_cents', 'H_qty', 'B_qty', 'M_qty')
BUY_FIELDS = ('model', 'security_id', 'quantity', 'limit_cents')
HEADROOM_FIELDS = ('model', 'payout', 'reserve1_usd', 'debit1_usd', 'room_to_limit_usd', 'reserve2_usd', 'paid_usd',
                   'minimum_archive_usd', 'minimum_limit_usd', 'free_at_archive_usd', 'free_at_limit_usd',
                   'headroom_bp', 'coefficient_max', 'scope', 'common_max', 'binding_books')
Vector = tuple[int, int, int]
Order = tuple[str, int, int]


class Stop(ValueError):
    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = {} if key is None else key


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def integer(text, key):
    if not isinstance(text, str) or re.fullmatch(r'[+-]?[0-9]+', text) is None:
        raise Stop('invalid integer in pinned input', key)
    try:
        return int(text)
    except ValueError as error:
        raise Stop('invalid integer in pinned input', key) from error


def amount_micro(text, key):
    try:
        value = Fraction(text) * MICRO
    except (ValueError, ZeroDivisionError, TypeError) as error:
        raise Stop('invalid USD in pinned input', key) from error
    require(value.denominator == 1, 'USD is finer than one millionth', key)
    return value.numerator


@dataclass(frozen=True)
class Shock:
    security_id: str
    archive_cents: int
    limit_cents: int
    quantities: Vector

    @property
    def gap_cents(self):
        return self.limit_cents - self.archive_cents

    def increments(self, cap_cents: int) -> Vector:
        share_micro = TICK_WITH_FEE * min(cap_cents, self.gap_cents)
        h, b, m = self.quantities
        return h * share_micro, b * share_micro, m * share_micro


@dataclass(frozen=True)
class Experiment:
    shocks: tuple[Shock, ...]
    buys: dict[str, list[Order]]
    headrooms: dict[str, Vector]
    reserves: Vector


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}

    def pinned(self, rel):
        key = {'path': rel}
        require(rel in PINS, 'path outside Sol 4 pinned inputs', key)
        path = self.root / rel
        try:
            require(path.resolve() == path, 'pinned input follows a symlink', key)
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise Stop('pinned input unavailable', key) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'pinned input SHA mismatch', key)
        self.hashes[rel] = digest
        return raw

    def table(self, rel, fields):
        raw = self.pinned(rel)
        try:
            reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
            require(tuple(reader.fieldnames or ()) == fields, 'unexpected CSV header', {'path': rel})
            rows = list(reader)
        except (UnicodeError, csv.Error) as error:
            raise Stop('invalid input CSV', {'path': rel}) from error
        require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                'invalid row width', {'path': rel})
        return rows


def read_shocks(rows):
    by_bit = {}
    for row in rows:
        bit = integer(row['bit'], row)
        sid = row['security_id']
        archive = integer(row['archive_cents'], row)
        limit = integer(row['limit_cents'], row)
        h = integer(row['H_qty'], row)
        b = integer(row['B_qty'], row)
        m = integer(row['M_qty'], row)
        require(bit not in by_bit and sid and 0 < archive < limit and min(h, b, m) >= 0 and h + b + m > 0,
                'invalid or duplicate shock definition', {'bit': bit, 'security_id': sid})
        by_bit[bit] = Shock(sid, archive, limit, (h, b, m))
    require(set(by_bit) == set(range(14)), 'missing or unexpected shock bit')
    shocks = tuple(by_bit[i] for i in range(14))
    ids = [row.security_id for row in shocks]
    require(ids == sorted(set(ids)) and sum(v > 0 for row in shocks for v in row.quantities) == 30,
            'price bits do not match the fixed first-packet universe')
    return shocks


def read_buys(rows):
    packets: dict[str, list[Order]] = {model: [] for model in MODELS}
    seen = set()
    for row in rows:
        model, sid = row['model'], row['security_id']
        q, price = integer(row['quantity'], row), integer(row['limit_cents'], row)
        key = (model, sid)
        require(model in packets and sid and key not in seen and q > 0 and price > 0,
                'invalid or duplicate second-packet buy', {'model': model, 'security_id': sid})
        seen.add(key)
        packets[model].append((sid, q, price))
    require(len(seen) == 20 and all(packets.values()), 'second-packet coverage differs from fixed 20 buys')
    return {model: sorted(rows) for model, rows in packets.items()}


def reserve_micro(orders):
    return sum(quantity * limit * TICK_WITH_FEE for _, quantity, limit in orders)


def read_headroom(rows, shocks, reserves):
    by_key = {}
    for row in rows:
        key = row['payout'], row['model']
        require(key[0] in PAYOUTS and key[1] in MODELS and key not in by_key and row['scope'] == 'ARCHIVE_R21',
                'invalid or duplicate R47 headroom', {'payout': key[0], 'model': key[1]})
        by_key[key] = row
    require(len(by_key) == len(PAYOUTS) * len(MODELS), 'headroom missing for payout or book')

    def validate_room(payout, model, column):
        row = by_key[payout, model]
        baseline_debit = sum(shock.archive_cents * shock.quantities[column] * TICK_WITH_FEE for shock in shocks)
        limit = sum(shock.limit_cents * shock.quantities[column] * TICK_WITH_FEE for shock in shocks)
        paid = amount_micro(row['paid_usd'], row)
        room = START_MICRO - baseline_debit + paid - reserves[column]
        expected = {'debit1_usd': baseline_debit, 'reserve1_usd': limit, 'room_to_limit_usd': limit - baseline_debit,
                    'reserve2_usd': reserves[column], 'free_at_archive_usd': room,
                    'free_at_limit_usd': room - limit + baseline_debit}
        require(limit <= START_MICRO and paid >= 0 and (payout != 'DELAY_ALL' or paid == 0) and
                all(amount_micro(row[name], row) == value for name, value in expected.items()),
                'headroom differs from pinned shocks, second reserve or payout', {'payout': payout, 'model': model})
        return room

    return {payout: (validate_room(payout, 'H', 0), validate_room(payout, 'B', 1), validate_room(payout, 'M', 2))
            for payout in PAYOUTS}


def read_inputs(sources):
    kit = sources.table(KIT, ('path', 'sha256'))
    require(len(kit) == len({row['path'] for row in kit}) == 8, 'invalid R48 input inventory', {'path': KIT})
    shocks = read_shocks(sources.table(SHOCKS, SHOCK_FIELDS))
    buys = read_buys(sources.table(BUYS, BUY_FIELDS))
    reserves = reserve_micro(buys['H']), reserve_micro(buys['B']), reserve_micro(buys['M'])
    headrooms = read_headroom(sources.table(HEADROOM, HEADROOM_FIELDS), shocks, reserves)
    return Experiment(shocks, buys, headrooms, reserves)
