"""Закрепленные входы для денежных сумм искусственного теста R44"""

import csv
import hashlib
import io
import re
import types
from collections import defaultdict
from fractions import Fraction
from pathlib import Path


BASE = 'ed43766a2ea40d474c57bb0844c502b4d90c0eee'
SIGNAL = '2020-02-28'
SCOPE = 'SYNTHETIC_ONLY'
MODELS = ('H', 'B', 'M')
CASES = ('MARK', 'TOUCH', 'NONE', 'BUY_ONLY', 'SELL_ONLY')
K_FIELDS = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
PREFLIGHT = 'research/hq_reviews/r44/inputs/preflight.csv'
PRICES = 'research/hq_reviews/r43/results/sol_4/output/prices.csv'
CONDITIONS = 'research/hq_reviews/r44/inputs/conditions.csv'
SYNTHETIC = 'research/hq_reviews/r44/inputs/synthetic.csv'
PRICING = 'research/hq_reviews/r43/results/sol_4/pricing.py'
PINS = {
    PREFLIGHT: 'eb38d191bb1b7e1fa1b75efef931bd47656e0a2bbb834c5fcfb0a579d05e184b',
    PRICES: 'c7803753dabcb723debe545a883d98876e6a04d5952421577877ed284729b136',
    CONDITIONS: '8f7b1df9e81da901c39c6420c8301a910289e4b499eac3d07087ded26b355922',
    SYNTHETIC: '4cf78c3c09c2c3f4afce7802012170991d4abb07556dcbfd1c310cff393b6f35',
    PRICING: 'a884fa6f65cd6b65c30998daa81d8c70a4507668c2d0dc3c9fdf70290bb0b818',
}
PREFLIGHT_FIELDS = (*K_FIELDS, 'rows', 'nonzero', 'open_rights', 'blocking_rights', 'reserve_usd', 'unused_usd',
                    'transition', 'submission', 'price_reads')
PRICES_FIELDS = (*K_FIELDS, 'security_id', 'trade_side', 'quantity', 'mark_usd', 'limit_usd', 'actual_depth', 'actual_execution')
CONDITIONS_FIELDS = ('security_id', 'trade_side', 'mark_cents', 'limit_cents', 'order_books', 'valuation_or_order_books',
                     'price_reads', 'submission')
SYNTHETIC_FIELDS = ('case', 'security_id', 'close_cents', 'scope')


class Stop(ValueError):
    status = 'STOP'

    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = key or {}


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


class Locked:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes = {}

    def read(self, rel):
        key = {'path': str(rel)}
        require(rel in PINS, 'path is not an allowed input', key)
        path = self.root / rel
        try:
            require(path.resolve() == path, 'input path follows symlink', key)
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise Stop('input unavailable', key) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'input SHA mismatch', key)
        self.hashes[rel] = digest
        return raw

    def csv(self, rel, columns):
        key = {'path': rel}
        try:
            reader = csv.DictReader(io.StringIO(self.read(rel).decode('utf-8-sig'), newline=''), strict=True)
            require(tuple(reader.fieldnames or ()) == columns, 'invalid CSV header', key)
            rows = list(reader)
        except (csv.Error, UnicodeError) as error:
            raise Stop('malformed CSV', key) from error
        require(rows and all(None not in row and all(isinstance(v, str) for v in row.values()) for row in rows),
                'empty or malformed CSV', key)
        return rows


def integer(value, key):
    require(isinstance(value, str) and re.fullmatch(r'[0-9]+', value) is not None, 'invalid integer quantity or cents', key)
    try:
        return int(value)
    except ValueError as error:
        raise Stop('invalid integer quantity or cents', key) from error


def cents(value, key):
    try:
        exact = 100 * Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('invalid exact price', key) from error
    require(exact > 0 and exact.denominator == 1, 'price must be positive exact cents', key)
    return exact.numerator


def validate_preflight(rows):
    books = {}
    want = {'H': (20, 13), 'B': (19, 14), 'M': (20, 14)}
    for row in rows:
        model = row['model']
        key = {'model': model, 'signal': row['signal']}
        require(model in MODELS and model not in books and row['signal'] == SIGNAL, 'invalid or duplicate preflight key', key)
        require((row['transition'], row['submission'], row['price_reads']) == ('STOP', 'STOP', '0'),
                'strict preflight status differs', key)
        require(all(re.fullmatch(r'[0-9a-f]{64}', row[k]) for k in K_FIELDS[2:]), 'invalid whole-input version', key)
        require(tuple(integer(row[k], key) for k in ('rows', 'nonzero')) == want[model], 'preflight coverage differs', key)
        books[model] = {k: row[k] for k in K_FIELDS}
    require(set(books) == set(MODELS), 'incomplete preflight coverage', {'path': PREFLIGHT})
    return books


def listed_books(value, key):
    names = value.split('|')
    require(len(names) == len(set(names)) and set(names) <= set(MODELS), 'invalid condition book list', key)
    return set(names)


def validate_conditions(rows, pricing):
    conditions = {}
    for row in rows:
        sid, side = row['security_id'], row['trade_side']
        key = {'security_id': sid}
        require(sid and sid == sid.strip() and sid not in conditions, 'invalid or duplicate price condition key', key)
        require(side in ('BUY', 'SELL') and (row['submission'], row['price_reads']) == ('STOP', '0'),
                'invalid price condition side or status', key)
        mark, limit = (integer(row[k], key) for k in ('mark_cents', 'limit_cents'))
        require(mark > 0 and limit == pricing.limit_cents(side, mark), 'price condition limit differs', key)
        orders = listed_books(row['order_books'], key)
        valuations = listed_books(row['valuation_or_order_books'], key)
        require(orders <= valuations, 'valuation coverage omits a book with an order', key)
        conditions[sid] = (side, mark, limit, orders)
    require(len(conditions) == 19, 'incomplete price condition coverage', {'path': CONDITIONS})
    return conditions


def validate_orders(rows, books, conditions):
    seen = set()
    by_issue = defaultdict(set)
    orders = {m: [] for m in MODELS}
    for row in rows:
        model, signal, sid = (row[k] for k in ('model', 'signal', 'security_id'))
        key = {'model': model, 'signal': signal, 'security_id': sid}
        require(model in books and sid in conditions and (model, signal, sid) not in seen,
                'invalid or duplicate order key', key)
        require({k: row[k] for k in K_FIELDS} == books[model], 'order version differs from preflight', key)
        require((row['actual_depth'], row['actual_execution']) == ('UNKNOWN', 'UNKNOWN'), 'order source status differs', key)
        side, mark, limit, order_books = conditions[sid]
        got = (row['trade_side'], cents(row['mark_usd'], key), cents(row['limit_usd'], key))
        require(got == (side, mark, limit) and model in order_books, 'order price terms differ from conditions', key)
        quantity = integer(row['quantity'], key)
        require(quantity > 0, 'nonzero order must have positive quantity', key)
        orders[model].append((sid, side, quantity, limit))
        seen.add((model, signal, sid))
        by_issue[sid].add(model)
    require({m: len(group) for m, group in orders.items()} == {'H': 13, 'B': 14, 'M': 14},
            'incomplete order coverage', {'path': PRICES})
    require(by_issue == {sid: value[3] for sid, value in conditions.items()}, 'incomplete order dependencies', {'path': PRICES})
    return {m: sorted(group) for m, group in orders.items()}


def index_synthetic(rows, conditions):
    closes = {}
    for row in rows:
        case, sid = row['case'], row['security_id']
        key = {'case': case, 'security_id': sid}
        require(case in CASES and sid in conditions and (case, sid) not in closes, 'invalid or duplicate synthetic price key', key)
        require(row['scope'] == SCOPE, 'invalid synthetic price scope', key)
        try:
            close = integer(row.get('close_cents'), key)
        except Stop as error:
            raise Stop('missing or nonpositive synthetic price', key) from error
        require(close > 0, 'missing or nonpositive synthetic price', key)
        side, mark, limit, _ = conditions[sid]
        adverse = limit + (1 if side == 'BUY' else -1)
        expected = {'MARK': mark, 'TOUCH': limit, 'NONE': adverse,
                    'BUY_ONLY': limit if side == 'BUY' else adverse, 'SELL_ONLY': limit if side == 'SELL' else adverse}
        require(close == expected[case], 'synthetic price differs from the case definition', key)
        closes[case, sid] = close
    missing = {(case, sid) for case in CASES for sid in conditions} - closes.keys()
    if missing:
        case, sid = min(missing)
        raise Stop('missing or nonpositive synthetic price', {'case': case, 'security_id': sid})
    return closes


def read_inputs(root):
    locked = Locked(root)
    tables = {
        'preflight': locked.csv(PREFLIGHT, PREFLIGHT_FIELDS),
        'prices': locked.csv(PRICES, PRICES_FIELDS),
        'conditions': locked.csv(CONDITIONS, CONDITIONS_FIELDS),
        'synthetic': locked.csv(SYNTHETIC, SYNTHETIC_FIELDS),
    }
    pricing = types.ModuleType('r44_pinned_r43_pricing')
    exec(compile(locked.read(PRICING), PRICING, 'exec'), pricing.__dict__)
    return tables, pricing, dict(locked.hashes)
