"""Разрешенные файлы R47, точная арифметика и контроль состава"""

import csv
import hashlib
import io
import json
from datetime import date
from fractions import Fraction
from pathlib import Path


BASE = 'c43a7bb2a0790ec221c22d443e18e4543a99e100'
ARCHIVE = 'ARCHIVE_R21'
PREPARATION = 'PREPARATION_ONLY'
FIRST_SIGNAL = '2019-12-31'
SECOND_SIGNAL = '2020-01-31'
PREP_SIGNAL = '2020-02-28'
NEXT_LABEL = '2020-03-02'
MODELS = ('H', 'B', 'M')
KIT = 'research/hq_reviews/r47/inputs/kit.csv'
FRAMES = 'research/hq_reviews/r47/inputs/frames.csv'
ORDERS = 'research/hq_reviews/r20/prefix/archive_orders.csv'
MODELED_EVENTS = 'research/hq_reviews/r21/all_events.csv'
MARKET = 'research/hq_reviews/r21/market'
MANIFEST = MARKET + '/manifest.csv'
MARKS = {signal: f'{MARKET}/{signal}/marks.csv' for signal in (FIRST_SIGNAL, SECOND_SIGNAL)}
EVENTS = {signal: f'{MARKET}/{signal}/events.csv' for signal in (FIRST_SIGNAL, SECOND_SIGNAL)}
FILLS = 'research/hq_reviews/r21/results/terra_a/fills.csv'
TICKETS = 'research/hq_reviews/r43/inputs/tickets.csv'
RIGHTS = 'research/hq_reviews/r45/results/sol_3/output/rights.csv'
PINS = {
    KIT: '99fbc4116a79d9ad66f3ec60e74fb55e20cf77c828868dc4f09cb75c0cbe369b',
    FRAMES: 'f34e003ab9b342f22250903c0d47b8e7cab4cbb4e5f18c0dc973cd3cf514e70b',
    ORDERS: 'adbc807c624d0ec8b1f82e09156c3c197a8bb997bcd2adcb5afc1e7f8d06c287',
    MODELED_EVENTS: 'eec6b048f9637fb028915e7d9a6a9076d3c970cdb52f7f4f75b1f9323bb7e009',
    MANIFEST: 'd3a61118326d6349e5ca1240b390e12dab1953bc7e309613fe4b6cb4bc5cbcd3',
    MARKS[FIRST_SIGNAL]: '65b63cac1487c36a55989965bf8345151ee5de3ccec769df127ea7fbd2ebc4b5',
    MARKS[SECOND_SIGNAL]: '0560809ff0cc42943979e20b5ac29e98ae8b7d610bbb62e4b2028ef8d6f37233',
    EVENTS[FIRST_SIGNAL]: '3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a',
    EVENTS[SECOND_SIGNAL]: '7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24',
    FILLS: 'b3585babdacf788d3a7da9d0e3e908ad49e52b6c0df63e94d107c9c713c8ca48',
    TICKETS: 'bd025d2458f21f0f57995978e5aa8ae563da873e094e11b1245948c0cf7fe63d',
    RIGHTS: 'bb2bacc5788ecaabcf86daf5b2569f467e5acf8d67b4f293318c29490033cbc1',
}
FRAME_FIELDS = ('date', 'signal', 'scope', 'universe_count', 'universe_sha256')
ORDER_FIELDS = ('model', 'signal', 'execution', 'security_id', 'held_at_signal', 'signed_order', 'signal_mark_usd',
                'order_limit_usd')
FILL_FIELDS = ('model', 'signal', 'execution', 'security_id', 'archived_fill', 'fill_price_usd')
MARK_FIELDS = ('signal', 'security_id', 'active', 'signal_at_utc', 'next_session', 'mark_usd')
EVENT_FIELDS = ('date', 'security_id', 'per_share_usd', 'scheduled_date')
MODELED_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')
BOOK_KEY = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
TICKET_FIELDS = ('model', 'signal', 'security_id', 'active', 'held', 'mark_usd', 'rule_status', 'target', 'change',
                 *BOOK_KEY[2:], 'submission')
RIGHT_FIELDS = (*BOOK_KEY, 'security_id', 'origin', 'planned_date', 'amount_usd', 'blocks_transition',
                'actual_credit', 'actual_available')


class Stop(ValueError):
    """Входов недостаточно для заявленного расчета"""

    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = {} if key is None else key


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def date_iso(value, key):
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise Stop('invalid date', key) from error
    require(parsed.isoformat() == value, 'invalid date', key)
    return value


def exact(value, key):
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError) as error:
        raise Stop('invalid rational value', key) from error


def usd_text(value):
    """Десятичная запись точной суммы без экспоненты"""
    amount = Fraction(value)
    rest = amount.denominator
    for factor in (2, 5):
        while rest % factor == 0:
            rest //= factor
    require(rest == 1, 'USD amount does not have a terminating decimal')
    scale = 1
    places = 0
    while scale % amount.denominator:
        scale *= 10
        places += 1
    digits = str(abs(amount.numerator) * scale // amount.denominator).zfill(places + 1)
    sign = '-' if amount < 0 else ''
    return f'{sign}{digits[:-places]}.{digits[-places:]}' if places else sign + digits


def universe_sha256(ids):
    raw = json.dumps(sorted(ids), separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


class Inputs:
    """Читает только закрепленные пути, по которым хватает указанных колонок"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}
        kit = self.table(KIT, ('path', 'sha256'))
        by_path = {row['path']: row['sha256'] for row in kit}
        require(len(kit) == len(by_path) == 15 and
                all(by_path.get(path) == digest for path, digest in PINS.items() if path not in (KIT, FRAMES)),
                'role inputs do not match R47 kit', {'path': KIT})

    def table(self, rel, fields):
        key = {'path': rel}
        require(rel in PINS, 'path not allowed for Sol 4 in R47', key)
        path = self.root / rel
        try:
            require(path.resolve() == path, 'input follows a symlink', key)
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


def frame_index(rows):
    by_key = {}
    for row in rows:
        day = date_iso(row['date'], row)
        signal = date_iso(row['signal'], row)
        scope = row['scope']
        key = (signal, day)
        require(key not in by_key and signal < day, 'invalid or duplicate frame key', row)
        is_archive = scope == ARCHIVE and signal in (FIRST_SIGNAL, SECOND_SIGNAL) and day <= '2020-02-03'
        is_request = scope == PREPARATION and key == (PREP_SIGNAL, NEXT_LABEL)
        require(is_archive or is_request, 'frame outside R47 scope', row)
        by_key[key] = row
    require(len(by_key) == 23 and (PREP_SIGNAL, NEXT_LABEL) in by_key, 'frame coverage differs from HQ schedule')
    return by_key
