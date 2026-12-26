"""Закрепленные заявки и снимки для самостоятельного прохода R46"""

import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple


BASE = '34c65585395941bebbfa742dc4132a11d1f7fa0e'
SIGNAL = '2020-02-28'
SCOPE = 'SYNTHETIC_ONLY'
MODELS = ('H', 'B', 'M')
CASES = ('WALK', 'DENSE', 'THIN', 'LAG', 'EDGE', 'BUY_ONLY', 'SELL_ONLY')
LEVELS = (1, 2, 3, 4)
K_FIELDS = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
TICKETS = 'research/hq_reviews/r43/inputs/tickets.csv'
CONDITIONS = 'research/hq_reviews/r44/inputs/conditions.csv'
PACKETS = 'research/hq_reviews/r45/results/sol_1/output/packets.csv'
KIT = 'research/hq_reviews/r46/inputs/kit.csv'
DEPTH = 'research/hq_reviews/r46/inputs/depth.csv'
PINS = {
    TICKETS: 'bd025d2458f21f0f57995978e5aa8ae563da873e094e11b1245948c0cf7fe63d',
    CONDITIONS: '8f7b1df9e81da901c39c6420c8301a910289e4b499eac3d07087ded26b355922',
    PACKETS: '13f6be0fbba9534f17003aca4092e44017c08764b57ebe91e516847ec23f9f0f',
    KIT: '2c2e533467408dd558494bbaaa6097d1c224e9fcd433d5ca48b0998f76f252dd',
    DEPTH: '21addd836e44a77296b0e3daa2780d45a317a52dd8e31941fd394599b82e00f9',
}
TICKET_FIELDS = ('model', 'signal', 'security_id', 'active', 'held', 'mark_usd', 'rule_status', 'target', 'change',
                 'account_sha256', 'queue_sha256', 'targets_sha256', 'submission')
PACKET_FIELDS = (*K_FIELDS, 'security_id', 'held', 'target', 'change', 'limit_cents', 'reserve_usd', 'required_exit', 'submission')
CONDITION_FIELDS = ('security_id', 'trade_side', 'mark_cents', 'limit_cents', 'order_books', 'valuation_or_order_books',
                    'price_reads', 'submission')
DEPTH_FIELDS = ('case', 'security_id', 'arrival_ms', 'level', 'bid_cents', 'bid_qty', 'ask_cents', 'ask_qty', 'scope')


class Stop(ValueError):
    status = 'STOP'

    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = key or {}


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def pinned_bytes(root, rel, pins):
    key = {'path': str(rel)}
    require(rel in pins, 'path is not an allowed input', key)
    path = Path(root).resolve() / rel
    try:
        require(path.resolve() == path, 'input path follows symlink', key)
        raw = path.read_bytes()
    except (OSError, RuntimeError) as error:
        raise Stop('input unavailable', key) from error
    digest = hashlib.sha256(raw).hexdigest()
    require(digest == pins[rel], 'input SHA mismatch', key)
    return raw, digest


def csv_table(raw, fields, path):
    key = {'path': path}
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        require(tuple(reader.fieldnames or ()) == fields, 'invalid CSV header', key)
        rows = list(reader)
    except (csv.Error, UnicodeError) as error:
        raise Stop('malformed CSV', key) from error
    require(rows and all(None not in row and all(isinstance(v, str) for v in row.values()) for row in rows),
            'empty or malformed CSV', key)
    return rows


def integer(value, key):
    require(isinstance(value, str) and re.fullmatch(r'[+-]?[0-9]+', value) is not None, 'invalid exact integer', key)
    try:
        return int(value)
    except ValueError as error:
        raise Stop('invalid exact integer', key) from error


def mark_cents(value, key):
    try:
        cents = Fraction(value) * 100
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('invalid exact signal mark', key) from error
    require(cents > 0 and cents.denominator == 1, 'signal mark is not positive exact cents', key)
    return cents.numerator


def sha_text(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def indexed(rows, fields):
    out = {}
    for row in rows:
        values = tuple(row[k] for k in fields)
        require(values not in out, 'duplicate input key', dict(zip(fields, values)))
        out[values] = row
    return out


class Order(NamedTuple):
    model: str
    security_id: str
    change: int
    limit_cents: int
    mark_cents: int


def model_set(value, key):
    items = value.split('|')
    require(len(items) == len(set(items)) and set(items) <= set(MODELS), 'invalid model dependencies', key)
    return set(items)


def build_orders(ticket_rows, packet_rows, condition_rows):
    fields = ('model', 'signal', 'security_id')
    tickets, packets = (indexed(rows, fields) for rows in (ticket_rows, packet_rows))
    require(tickets.keys() == packets.keys() and Counter(k[0] for k in tickets) == {'H': 20, 'B': 19, 'M': 20},
            'incomplete ticket or packet coverage')
    versions, marks, orders = {}, {}, []
    valued = defaultdict(set)
    sent = defaultdict(set)
    terms = defaultdict(set)
    for identity, row in tickets.items():
        model, signal, sid = identity
        key = dict(zip(fields, identity))
        packet = packets[identity]
        require(signal == SIGNAL and sid and sid == sid.strip() and row['active'] in ('True', 'False') and
                row['submission'] == packet['submission'] == 'STOP', 'ticket identity or status differs', key)
        version = tuple(row[k] for k in K_FIELDS)
        require(tuple(packet[k] for k in K_FIELDS) == version and all(sha_text(v) for v in version[2:]) and
                versions.setdefault(model, version) == version, 'packet version differs', key)
        held, target, change = (integer(row[k], key) for k in ('held', 'target', 'change'))
        require((held, target, change) == tuple(integer(packet[k], key) for k in ('held', 'target', 'change')) and
                min(held, target, held + change) >= 0, 'packet quantities differ', key)
        exit_required = row['active'] == 'False' and held > 0
        require((row['active'] == 'True' or held + change == 0) and
                packet['required_exit'] == ('YES' if exit_required else 'NO'), 'required exit differs', key)
        mark = mark_cents(row['mark_usd'], key)
        require(marks.setdefault(sid, mark) == mark, 'signal mark differs across books', key)
        if held > 0 or change != 0:
            valued[sid].add(model)
        if change != 0:
            side = 'BUY' if change > 0 else 'SELL'
            limit = (105 * mark) // 100 if change > 0 else (95 * mark + 99) // 100
            require(integer(packet['limit_cents'], key) == limit, 'side limit differs', key)
            orders.append(Order(model, sid, change, limit, mark))
            sent[sid].add(model)
            terms[sid].add((side, mark, limit))
        else:
            require(packet['limit_cents'] == 'NOT_APPLICABLE', 'limit on zero change', key)
    require(Counter(o.model for o in orders) == {'H': 13, 'B': 14, 'M': 14}, 'incomplete order coverage')
    conditions = indexed(condition_rows, ('security_id',))
    require(len(conditions) == 19 and {k[0] for k in conditions} == set(valued) == set(sent), 'incomplete conditions coverage')
    for (sid,), row in conditions.items():
        key = {'security_id': sid}
        want = (row['trade_side'], integer(row['mark_cents'], key), integer(row['limit_cents'], key))
        require(terms[sid] == {want} and model_set(row['order_books'], key) == sent[sid] and
                model_set(row['valuation_or_order_books'], key) == valued[sid] and
                (row['price_reads'], row['submission']) == ('0', 'STOP'), 'conditions differ from approved limits', key)
    return sorted(orders, key=lambda o: (MODELS.index(o.model), o.security_id))


def arrival(case):
    return 100 if case == 'LAG' else 0


def build_snapshots(depth_rows, security_ids):
    by_snapshot = defaultdict(dict)
    integers = ('arrival_ms', 'level', 'bid_cents', 'bid_qty', 'ask_cents', 'ask_qty')
    for row in depth_rows:
        case, sid = row['case'], row['security_id']
        key = {'case': case, 'security_id': sid, 'level': row['level']}
        require(case in CASES and sid in security_ids and row['scope'] == SCOPE, 'invalid synthetic snapshot identity', key)
        values = {k: integer(row[k], key) for k in integers}
        level = values['level']
        require(level in LEVELS and level not in by_snapshot[case, sid], 'invalid or duplicate depth level', key)
        require(values['arrival_ms'] == arrival(case), 'snapshot has no matching arrival time', key)
        require(min(values['bid_cents'], values['ask_cents']) > 0 and min(values['bid_qty'], values['ask_qty']) >= 0,
                'invalid level price or size', key)
        by_snapshot[case, sid][level] = values
    expected = {(c, sid) for c in CASES for sid in security_ids}
    require(set(by_snapshot) == expected, 'incomplete snapshot coverage', {'path': DEPTH})
    result = {}
    for (case, sid), record in sorted(by_snapshot.items()):
        require(set(record) == set(LEVELS), 'incomplete snapshot levels', {'case': case, 'security_id': sid})
        result[case, sid] = tuple(record[level] for level in LEVELS)
    return result


def read_inputs(root):
    hashes = {}

    def read(rel, fields):
        raw, hashes[rel] = pinned_bytes(root, rel, PINS)
        return csv_table(raw, fields, rel)

    kit = indexed(read(KIT, ('path', 'sha256')), ('path',))
    require(len(kit) == 5 and all(sha_text(row['sha256']) for row in kit.values()) and
            all(kit.get((p,), {}).get('sha256') == PINS[p] for p in (TICKETS, CONDITIONS, PACKETS)),
            'role input differs from the five-file HQ kit', {'path': KIT})
    orders = build_orders(read(TICKETS, TICKET_FIELDS), read(PACKETS, PACKET_FIELDS), read(CONDITIONS, CONDITION_FIELDS))
    snapshots = build_snapshots(read(DEPTH, DEPTH_FIELDS), {o.security_id for o in orders})
    return orders, snapshots, hashes
