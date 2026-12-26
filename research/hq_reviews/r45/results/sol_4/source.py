"""Закрепленные данные для перечня цен R45"""

import csv
import hashlib
import io
import json
import re
from fractions import Fraction
from pathlib import Path


BASE = '27eb213ca1f456be88cbf62c4e269aa48497818f'
SIGNAL = '2020-02-28'
BOUNDARY = '2020-03-02'
MODELS = ('H', 'B', 'M')
K_FIELDS = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
REQUEST = 'research/hq_reviews/r45/inputs/request.json'
KIT = 'research/hq_reviews/r45/inputs/kit.csv'
PREFLIGHT = 'research/hq_reviews/r44/inputs/preflight.csv'
TICKETS = 'research/hq_reviews/r43/inputs/tickets.csv'
LIMITS = 'research/hq_reviews/r43/results/sol_4/output/prices.csv'
CONDITIONS = 'research/hq_reviews/r44/inputs/conditions.csv'
ACCOUNTS = {m: f'research/hq_reviews/r34/inputs/{m}.account.json' for m in MODELS}
PINS = {
    REQUEST: 'aeb39bb2a793831b960456a08885f4bc94908911a4830ec16af2c719c4265e74',
    KIT: '5a310447b127f306d7ab871b1c244582ece4cf8b2e0c2f271c95d83e727a05d2',
    PREFLIGHT: 'eb38d191bb1b7e1fa1b75efef931bd47656e0a2bbb834c5fcfb0a579d05e184b',
    TICKETS: 'bd025d2458f21f0f57995978e5aa8ae563da873e094e11b1245948c0cf7fe63d',
    LIMITS: 'c7803753dabcb723debe545a883d98876e6a04d5952421577877ed284729b136',
    CONDITIONS: '8f7b1df9e81da901c39c6420c8301a910289e4b499eac3d07087ded26b355922',
}
PREFLIGHT_FIELDS = (*K_FIELDS, 'rows', 'nonzero', 'open_rights', 'blocking_rights', 'reserve_usd', 'unused_usd',
                    'transition', 'submission', 'price_reads')
TICKET_FIELDS = ('model', 'signal', 'security_id', 'active', 'held', 'mark_usd', 'rule_status', 'target', 'change',
                 'account_sha256', 'queue_sha256', 'targets_sha256', 'submission')
LIMIT_FIELDS = (*K_FIELDS, 'security_id', 'trade_side', 'quantity', 'mark_usd', 'limit_usd', 'actual_depth', 'actual_execution')
CONDITION_FIELDS = ('security_id', 'trade_side', 'mark_cents', 'limit_cents', 'order_books', 'valuation_or_order_books',
                    'price_reads', 'submission')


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


def sha256_text(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def validate_boundary(request):
    key = {'path': REQUEST, 'boundary': BOUNDARY}
    expected = {'signal': SIGNAL, 'boundary': BOUNDARY, 'policy': 'STRICT', 'scope': 'PREPARATION_ONLY', 'market': 'US',
                'authorization': 'NOT_GRANTED', 'transition': 'STOP', 'submission': 'STOP', 'event_coverage': 'UNKNOWN'}
    require(isinstance(request, dict) and request.get('models') == list(MODELS) and
            all(request.get(k) == v for k, v in expected.items()), 'invalid closed preparation boundary', key)
    assembly = request.get('assembly')
    require(isinstance(assembly, str) and re.fullmatch(r'[0-9a-f]{40}', assembly) is not None,
            'invalid HQ assembly version', key)
    for name in ('allowed_new_observations', 'allowed_optimizations', 'allowed_trades', 'annual_slots_granted', 'price_reads'):
        value = request.get(name)
        require(type(value) is int and value == 0, 'nonzero or invalid budget at the closed boundary', {**key, 'field': name})


def resolve_manifest(request, rows):
    kit = {}
    for row in rows:
        rel, digest = row['path'], row['sha256']
        require(rel not in kit and sha256_text(digest), 'invalid or duplicate kit item', {'path': rel})
        kit[rel] = digest
    require(len(kit) == 11 and kit == request.get('inputs'), 'kit differs from the HQ request', {'path': KIT})
    require(all(kit.get(rel) == PINS[rel] for rel in (PREFLIGHT, TICKETS, LIMITS, CONDITIONS)) and
            all(rel in kit for rel in ACCOUNTS.values()), 'required role input is outside the HQ kit', {'path': KIT})
    synthetic = request.get('synthetic_only')
    require(isinstance(synthetic, dict) and set(synthetic) == {'bounds.csv', 'ledger.csv', 'portfolios.csv'} and
            all(sha256_text(digest) for digest in synthetic.values()), 'invalid synthetic references', {'path': REQUEST})
    return kit


def integer(value, key):
    require(isinstance(value, str) and re.fullmatch(r'[+-]?[0-9]+', value) is not None, 'invalid integer quantity or cents', key)
    try:
        return int(value)
    except ValueError as error:
        raise Stop('invalid integer quantity or cents', key) from error


def signal_price_cents(value, key):
    require(isinstance(value, str), 'missing or invalid signal price', key)
    try:
        cents = 100 * Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('missing or invalid signal price', key) from error
    require(cents > 0 and cents.denominator == 1, 'signal price must be positive exact cents', key)
    return cents.numerator


def read_inputs(root):
    locked = Locked(root)
    try:
        request = json.loads(locked.read(REQUEST))
    except (json.JSONDecodeError, UnicodeError) as error:
        raise Stop('malformed HQ request', {'path': REQUEST}) from error
    validate_boundary(request)
    kit = resolve_manifest(request, locked.csv(KIT, ('path', 'sha256')))
    tables = {
        'preflight': locked.csv(PREFLIGHT, PREFLIGHT_FIELDS),
        'tickets': locked.csv(TICKETS, TICKET_FIELDS),
        'limits': locked.csv(LIMITS, LIMIT_FIELDS),
        'conditions': locked.csv(CONDITIONS, CONDITION_FIELDS),
    }
    return request, kit, tables, dict(locked.hashes)
