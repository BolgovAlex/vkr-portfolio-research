"""Проверка закрепленных BEFORE и полного переданного пакета R39"""

import csv
import hashlib
import io
import re
import types
from fractions import Fraction
from pathlib import Path


POSITIONS = 'research/hq_reviews/r38/results/sol_1/output/issues.csv'
TRIAL = 'research/hq_reviews/r39/inputs/trial.csv'
R38 = 'research/hq_reviews/r38/results/terra_a/pairwise.py'
PINS = {
    POSITIONS: 'c25cc04276cb98f38050746ff91912f2c8e0954f19fced4bb9de63c3ac636877',
    TRIAL: '749d1a9521016f10c9ef7bfbf76d6f852ae61963afc3ecf98e1906392d807209',
    R38: '5149c930d99bdc74974b5220f312aadf1f0489b703ade2e34497208e08be31a3',
}
POSITION_FIELDS = ('model', 'signal', 'scope', 'authorization', 'submission', 'case', 'security_id',
                   'active', 'shares', 'mark_usd', 'value_usd', 'weight', 'slack_10_usd')
TRIAL_FIELDS = ('model', 'signal', 'security_id', 'cash_limited_signed')
MODELS = ('H', 'B', 'M')
SIGNAL = '2020-02-28'


class Stop(ValueError):
    """Явный отказ с ключом для передачи штабу"""

    status = 'STOP'

    def __init__(self, reason, key=None):
        super().__init__(str(reason))
        self.key = dict(key or {})


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


class Locked:
    """Перед открытием запретить символические ссылки и проверить SHA"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.used = {}

    def read(self, rel):
        require(rel in PINS, 'path is not an allowed input', {'path': str(rel)})
        path = self.root / rel
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError) as error:
            raise Stop('input path resolution failed', {'path': rel}) from error
        require(path.is_relative_to(self.root) and resolved == path, 'input path follows symlink', {'path': rel})
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise Stop('input unavailable', {'path': rel}) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'input SHA mismatch', {'path': rel})
        self.used[rel] = digest
        return raw


def csv_rows(raw, fields, *, before_only=False):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        require(tuple(reader.fieldnames or ()) == fields, 'invalid CSV header')
        rows = [row for row in reader if not before_only or row.get('case') == 'BEFORE']
    except (csv.Error, UnicodeError) as error:
        raise Stop('malformed CSV') from error
    require(rows and all(None not in row and all(isinstance(v, str) for v in row.values()) for row in rows),
            'empty or malformed CSV')
    return rows


def integer(value, label, key):
    require(isinstance(value, str) and re.fullmatch(r'[+-]?[0-9]+', value.strip()) is not None,
            label + ' must be an integer', key)
    try:
        return int(value)
    except ValueError as error:
        raise Stop(label + ' must be an integer', key) from error


def mark_cents(value, key):
    try:
        mark = 100 * Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('mark is not exact', key) from error
    require(mark.denominator == 1 and mark > 0, 'mark must be positive exact cents', key)
    return mark.numerator


def load_context(locked):
    """Использовать только BEFORE, не анализировать прочие случаи источника"""
    positions = csv_rows(locked.read(POSITIONS), POSITION_FIELDS, before_only=True)
    raw_code = locked.read(R38)
    module = types.ModuleType('r39_pinned_r38_pairwise')
    module.__file__ = str(locked.root / R38)
    exec(compile(raw_code, R38, 'exec'), module.__dict__)
    require(module.NET == Fraction(9997, 10000), 'R38 fee differs')
    result = {}
    for row in positions:
        key = (row['model'], row['signal'], row['security_id'])
        identity = dict(zip(('model', 'signal', 'security_id'), key))
        require(row['model'] in MODELS and row['signal'] == SIGNAL and row['security_id'] and
                row['security_id'] == row['security_id'].strip(), 'invalid BEFORE key', identity)
        require(key not in result, 'duplicate BEFORE key', identity)
        require(row['scope'] == 'CONDITIONAL' and row['authorization'] == 'NOT_GRANTED' and
                row['submission'] == 'STOP' and row['active'] in ('True', 'False'),
                'BEFORE status differs', identity)
        held = integer(row['shares'], 'BEFORE shares', identity)
        require(held >= 0, 'BEFORE position is short', identity)
        result[key] = {'model': row['model'], 'signal': row['signal'], 'security_id': row['security_id'],
                       'active': row['active'] == 'True', 'held': held, 'mark': mark_cents(row['mark_usd'], identity)}
    require(len(result) == 59 and {key[0] for key in result} == set(MODELS), 'BEFORE coverage differs')
    return result, module.NET


def prepare_rows(before, rows):
    """Проверить все ключи до отбора нулей и сохранить нулевые изменения"""
    require(isinstance(rows, list), 'rows must be a list')
    seen = {}
    for row in rows:
        require(isinstance(row, dict), 'row must be a dictionary')
        key = tuple(row.get(name) for name in ('model', 'signal', 'security_id'))
        identity = dict(zip(('model', 'signal', 'security_id'), key))
        require(all(isinstance(x, str) and x for x in key), 'invalid package key', identity)
        require(key in before, 'unknown package key', identity)
        require(key not in seen, 'duplicate package key', identity)
        change = integer(row.get('cash_limited_signed'), 'cash_limited_signed', identity)
        origin = before[key]
        after = origin['held'] + change
        require(after >= 0, 'package creates short position', identity)
        require(origin['active'] or after == 0, 'inactive security remains held', identity)
        mark = origin['mark']
        side = 'BUY' if change > 0 else 'SELL' if change < 0 else 'ZERO'
        limit = (105 * mark) // 100 if side == 'BUY' else (95 * mark + 99) // 100 if side == 'SELL' else None
        seen[key] = {**origin, 'change': change, 'after': after, 'side': side, 'limit': limit}
    require(set(seen) == set(before), 'package has incomplete coverage')
    return [seen[key] for key in sorted(seen, key=lambda x: (MODELS.index(x[0]), x[1], x[2]))]


def group_rows(rows, model, side):
    chosen = [row for row in rows if row['model'] == model and row['side'] != 'ZERO' and
              (side == 'ALL' or row['side'] == side)]
    return [{'security_id': row['security_id'], 'side': row['side'], 'Q': abs(row['change']),
             'S': row['mark'], 'L': row['limit']} for row in chosen]
