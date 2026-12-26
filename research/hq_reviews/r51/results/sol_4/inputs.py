"""Подготовленные позиции R51 и ставки прав в закрытом окне февраля"""

import csv
import hashlib
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path


BASE = 'fa35a3658e1e9a7ab84d16b0dd1db2580ac378a9'
SCOPE = 'PREFIX_R25_R33'
MODELS = ('H', 'B', 'M')
PAIRS = (('B', 'H'), ('H', 'M'), ('B', 'M'))
VARIANTS = ('FULL_MINUS_OLD', 'FULL_MINUS_EXIT')
FEE_BASE_BP = 3
FEE_SENSITIVITY_BP = (0, FEE_BASE_BP, 10)
MICRO_PER_CENT = 10_000
MICRO_PER_USD = 1_000_000
CLOSE_FIRST = '2020-02-03'
CLOSE_LAST = '2020-02-28'
REL = 'research/hq_reviews/r51/inputs'
KIT = f'{REL}/kit.csv'
POSITIONS = f'{REL}/positions.csv'
RIGHTS = 'research/hq_reviews/r33/results/terra_b/output/rights.csv'
PINS = {
    KIT: '21fa6d7c443b13834df912dc83d089f02c8272514acddefb9df4fae0baace6f1',
    POSITIONS: '1817f24c0c9fa89d828f54aebc80c33e3354bf9b446f0f51d11d0cf1122aca18',
    RIGHTS: '64506bd0e9a308ca471213765ad7f2025968bfc06287eec54813cfe5372340fb',
}
POSITION_FIELDS = ('model', 'security_id', 'symbol', 'active', 'column_index0', 'before', 'change', 'after', 'mark_cents',
                   'close_0203_cents', 'limit_cents', 'fee_micro', 'close_0228_cents', 'scope')
RIGHT_FIELDS = ('model', 'security_id', 'symbol', 'origin', 'quantity_before', 'per_share_usd', 'amount_usd',
                'planned_date', 'planned_weekday', 'entry', 'status_at_2020_02_28', 'paid_date', 'source_admission',
                'scope', 'actual_credit', 'cash_available')


class Stop(ValueError):
    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = {} if key is None else key


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def integer(text, key):
    if not isinstance(text, str) or re.fullmatch(r'[+-]?[0-9]+', text) is None:
        raise Stop('invalid integer in the prepared input', key)
    try:
        return int(text)
    except ValueError as error:
        raise Stop('invalid integer in the prepared input', key) from error


def amount_micro(text, key):
    try:
        amount = Fraction(text) * MICRO_PER_USD
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('invalid dividend amount', key) from error
    require(amount.denominator == 1, 'dividend amount is finer than one millionth', key)
    return amount.numerator


def iso_date(text, key):
    try:
        parsed = date.fromisoformat(text)
    except (ValueError, TypeError) as error:
        raise Stop('invalid right origin', key) from error
    require(parsed.isoformat() == text, 'right origin is not in ISO format', key)
    return text


@dataclass(frozen=True)
class Position:
    model: str
    security_id: str
    symbol: str
    active: bool
    before: int
    change: int
    after: int
    price_cents: int
    limit_cents: int | None
    fee_micro: int
    end_cents: int


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}

    def table(self, rel, fields):
        key = {'path': rel}
        require(rel in PINS, 'path outside pinned R51 inputs', key)
        path = self.root / rel
        try:
            require(path.resolve() == path, 'pinned input follows a symlink', key)
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise Stop('pinned input unavailable', key) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'pinned input SHA mismatch', key)
        self.hashes[rel] = digest
        try:
            reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
            require(tuple(reader.fieldnames or ()) == fields, 'unexpected CSV header', key)
            rows = list(reader)
        except (UnicodeError, csv.Error) as error:
            raise Stop('invalid input CSV', key) from error
        require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                'invalid row width', key)
        return rows


def parse_positions(rows):
    by_key = {}
    common = {}
    active_columns = set()
    for row in rows:
        model, sid, symbol = (row[field] for field in ('model', 'security_id', 'symbol'))
        identity = model, sid
        key = {'model': model, 'security_id': sid}
        require(model in MODELS and sid and symbol and identity not in by_key and row['scope'] == SCOPE,
                'invalid or duplicate position', key)
        require(row['active'] in ('0', '1'), 'unknown activity flag', key)
        active = row['active'] == '1'
        if active:
            column = integer(row['column_index0'], key)
            active_columns.add(column)
        else:
            require(row['column_index0'] == '', 'inactive issue has a forecast column', key)
        before, change, after, mark, price, fee, end = (integer(row[field], key) for field in (
            'before', 'change', 'after', 'mark_cents', 'close_0203_cents', 'fee_micro', 'close_0228_cents'))
        limit = integer(row['limit_cents'], key) if row['limit_cents'] else None
        require(before + change == after and min(before, after) >= 0 and min(mark, price, end) > 0 and
                fee == FEE_BASE_BP * abs(change) * price, 'position or saved commission does not reconcile', key)
        require(active or (change <= 0 and after == 0), 'inactive issue is not closed in FULL', key)
        if change:
            require(limit is not None and limit > 0 and (price <= limit if change > 0 else price >= limit),
                    'saved execution outside its limit', key)
        metadata = (symbol, active, row['column_index0'], mark, price, end)
        require(common.setdefault(sid, metadata) == metadata, 'shared price or activity differs across books', key)
        by_key[identity] = Position(model, sid, symbol, active, before, change, after, price, limit, fee, end)
    require(len(common) == 22 and len(by_key) == 66 and sum(entry[1] for entry in common.values()) == 16 and
            active_columns == set(range(16)) and
            set(by_key) == {(model, sid) for model in MODELS for sid in common},
            'position coverage differs from prepared R51 universe')
    return by_key


def parse_rights(rows, positions):
    model_events = set()
    event_rates: dict[tuple[str, str], int] = {}
    covered_models = defaultdict(set)
    for row in rows:
        model, sid = row['model'], row['security_id']
        key = {field: row[field] for field in ('model', 'security_id', 'origin')}
        origin = iso_date(row['origin'], key)
        identity = (model, sid, origin)
        require(model in MODELS and sid and identity not in model_events and row['actual_credit'] == 'UNKNOWN' and
                row['cash_available'] == 'UNKNOWN' and row['scope'] == 'ARCHIVE_MODEL_CONDITIONAL' and
                row['source_admission'] == 'SOURCE_CONDITIONAL', 'right disagrees with source scope', key)
        model_events.add(identity)
        if origin <= CLOSE_FIRST:
            require(row['entry'] == 'OPEN_AT_2020_02_03', 'old right marked as a new February event', key)
            continue
        require(origin <= CLOSE_LAST and row['entry'] == 'NEW_IN_WINDOW' and (model, sid) in positions,
                'new right outside saved February window', key)
        position = positions[model, sid]
        rate = amount_micro(row['per_share_usd'], key)
        quantity = integer(row['quantity_before'], key)
        require(position.symbol == row['symbol'] and rate > 0 and quantity == position.after and
                rate * quantity == amount_micro(row['amount_usd'], key), 'new right amount or position mismatch', key)
        event_key = (sid, origin)
        require(event_rates.setdefault(event_key, rate) == rate, 'rate differs across books', key)
        covered_models[event_key].add(model)
    require(len(model_events) == 27 and len(event_rates) == 7 and all(v == set(MODELS) for v in covered_models.values()),
            'right coverage differs from R33 source')
    rates = defaultdict(int)
    for (sid, _), rate in event_rates.items():
        rates[sid] += rate
    return dict(rates), event_rates


def read_inputs(sources):
    kit = sources.table(KIT, ('path', 'sha256'))
    version_by_path = {row['path']: row['sha256'] for row in kit}
    require(len(kit) == len(version_by_path) == 9 and version_by_path.get(RIGHTS) == PINS[RIGHTS],
            'source inventory differs from R51', {'path': KIT})
    positions = parse_positions(sources.table(POSITIONS, POSITION_FIELDS))
    rates, events = parse_rights(sources.table(RIGHTS, RIGHT_FIELDS), positions)
    return positions, rates, events
