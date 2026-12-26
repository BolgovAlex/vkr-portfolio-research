"""Проверка закрепленных заявок и условий R40 до чтения новой цены"""

import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from pricing import limit_cents


BASE = '8e452612ecafbe9a55ca03ca04ecac525c1d99d6'
SIGNAL = '2020-02-28'
MODELS = ('H', 'B', 'M')
K_FIELDS = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
TICKETS = 'research/hq_reviews/r43/inputs/tickets.csv'
WITNESSES = 'research/hq_reviews/r40/results/terra_a/output/witnesses.csv'
PINS = {
    TICKETS: 'bd025d2458f21f0f57995978e5aa8ae563da873e094e11b1245948c0cf7fe63d',
    WITNESSES: '365ddb95bf4aef1c639a34dcf90deb76098cfa69198b86667477506f8bc01d69',
}
TICKET_FIELDS = ('model', 'signal', 'security_id', 'active', 'held', 'mark_usd', 'rule_status', 'target', 'change',
                 'account_sha256', 'queue_sha256', 'targets_sha256', 'submission')
WITNESS_FIELDS = ('model', 'signal', 'side', 'witness', 'security_id', 'trade_side', 'quantity', 'mark_usd', 'limit_usd',
                  'first_level_shares', 'second_level_shares', 'first_notional_usd', 'loss_usd_exact',
                  'group_notional_usd', 'group_loss_usd_exact', 'group_limit_usd_exact', 'passes', 'actual_depth',
                  'execution', 'authorization')
WITNESS_TYPES = {'minimum', 'max_failure', 'guarantee', 'ambiguity_pass', 'ambiguity_fail'}


class Stop(ValueError):
    status = 'STOP'

    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = key or {}


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


def checked_table(root, rel, columns):
    key = {'path': str(rel)}
    require(rel in PINS, 'path is not an allowed input', key)
    path = root / rel
    try:
        require(path.resolve() == path, 'input path follows symlink', key)
        raw = path.read_bytes()
    except (OSError, RuntimeError) as error:
        raise Stop('input unavailable', key) from error
    digest = hashlib.sha256(raw).hexdigest()
    require(digest == PINS[rel], 'input SHA mismatch', key)
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        require(tuple(reader.fieldnames or ()) == columns, 'invalid CSV header', key)
        rows = list(reader)
    except (csv.Error, UnicodeError) as error:
        raise Stop('malformed CSV', key) from error
    require(rows and all(None not in row and all(isinstance(v, str) for v in row.values()) for row in rows),
            'empty or malformed CSV', key)
    return rows, digest


def integer(value, key):
    require(re.fullmatch(r'[+-]?[0-9]+', value) is not None, 'invalid integer quantity', key)
    try:
        return int(value)
    except ValueError as error:
        raise Stop('invalid integer quantity', key) from error


def cents(value, key):
    try:
        scaled = 100 * Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('invalid exact price', key) from error
    require(scaled > 0 and scaled.denominator == 1, 'price must be positive exact cents', key)
    return scaled.numerator


def ticket_terms(rows):
    """Проверить 59 ключей и взять только изменение после кассовой отсечки"""
    orders, versions, marks, seen = {}, {}, {}, set()
    clipped = 0
    for row in rows:
        model, signal, sid = (row[k] for k in ('model', 'signal', 'security_id'))
        order_key = (model, signal, sid)
        key = {'model': model, 'signal': signal, 'security_id': sid}
        require(model in MODELS and signal == SIGNAL and sid and sid == sid.strip() and order_key not in seen,
                'invalid or duplicate ticket key', key)
        seen.add(order_key)
        require(row['submission'] == 'STOP' and row['active'] in ('True', 'False') and row['rule_status'] in ('HOLD', 'CELL'),
                'invalid ticket status', key)
        version = tuple(row[k] for k in K_FIELDS[2:])
        require(all(re.fullmatch(r'[0-9a-f]{64}', value) for value in version) and versions.setdefault(model, version) == version,
                'invalid or inconsistent whole-input version', key)
        held, target, change = (integer(row[k], key) for k in ('held', 'target', 'change'))
        require(min(held, target, held + change) >= 0 and (row['active'] == 'True' or held + change == 0),
                'short position or inactive remainder', key)
        intended = target - held
        require((0 <= change <= intended) if intended > 0 else change == intended, 'change differs from cash-cut contract', key)
        clipped += intended > change >= 0
        mark = cents(row['mark_usd'], key)
        require(marks.setdefault(sid, mark) == mark, 'issue mark differs between books', key)
        if change != 0:
            side = 'BUY' if change > 0 else 'SELL'
            orders[order_key] = {**{k: row[k] for k in K_FIELDS}, 'security_id': sid, 'trade_side': side,
                                 'quantity': abs(change), 'mark_cents': mark, 'limit_cents': limit_cents(side, mark)}
    require(Counter(key[0] for key in seen) == {'H': 20, 'B': 19, 'M': 20}, 'incomplete ticket coverage', {'path': TICKETS})
    require(Counter(key[0] for key in orders) == {'H': 13, 'B': 14, 'M': 14}, 'incomplete order coverage', {'path': TICKETS})
    return orders, {'tickets': len(seen), 'zero_changes': len(seen) - len(orders), 'cash_clipped_buys': clipped,
                    'ticket_issues': len(marks), 'zero_only_issues': sorted(marks.keys() - {k[2] for k in orders})}


def verify_witness_terms(rows, orders):
    """Сверить ценовые поля каждого сохраненного свидетеля без расчета глубины"""
    types = defaultdict(set)
    for row in rows:
        model, signal, sid, tag = (row[k] for k in ('model', 'signal', 'security_id', 'witness'))
        order_key = (model, signal, sid)
        key = {'model': model, 'signal': signal, 'security_id': sid, 'witness': tag}
        require(order_key in orders and tag in WITNESS_TYPES and tag not in types[order_key], 'invalid or duplicate R40 witness key', key)
        require((row['side'], row['actual_depth'], row['execution'], row['authorization']) ==
                ('ALL', 'UNKNOWN', 'UNKNOWN', 'NOT_GRANTED'), 'R40 witness status differs', key)
        got = (row['trade_side'], integer(row['quantity'], key), cents(row['mark_usd'], key), cents(row['limit_usd'], key))
        order = orders[order_key]
        expected = tuple(order[k] for k in ('trade_side', 'quantity', 'mark_cents', 'limit_cents'))
        require(got == expected, 'R40 witness pricing terms differ from the ticket', key)
        types[order_key].add(tag)
    require(set(types) == set(orders) and all(tags == WITNESS_TYPES for tags in types.values()),
            'incomplete R40 witness coverage', {'path': WITNESSES})
    return len(rows)


def read_inputs(root):
    root = Path(root).resolve()
    tickets, tickets_sha = checked_table(root, TICKETS, TICKET_FIELDS)
    witnesses, witnesses_sha = checked_table(root, WITNESSES, WITNESS_FIELDS)
    orders, counts = ticket_terms(tickets)
    counts['r40_witness_terms_checked'] = verify_witness_terms(witnesses, orders)
    return orders, counts, {TICKETS: tickets_sha, WITNESSES: witnesses_sha}
