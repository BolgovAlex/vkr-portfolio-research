"""Прием подготовленных оценок и исполнений на участке R25–R33"""

import csv
import hashlib
import io
import re
from datetime import date
from pathlib import Path


BASE = '1b3f2083aa4c56c84b97b6c91c85a1b9a24aa9b8'
SCOPE = 'PREFIX_R25_R33'
MODELS = ('H', 'B', 'M')
PAIRS = (('B', 'H'), ('H', 'M'), ('B', 'M'))
PERIODS = {'WHOLE': (0, 40), 'JAN': (0, 21), 'FEB': (21, 40)}
MICRO_PER_CENT = 10_000
COMMISSION_MICRO_PER_CENT = 3
REL = 'research/hq_reviews/r50/inputs'
KIT = f'{REL}/kit.csv'
PANEL = f'{REL}/panel.csv'
TRADES = f'{REL}/trades.csv'
PINS = {
    KIT: 'ebcde697dee696bc503aedd2338ceb813f0b062c117f8d7743b3224654872496',
    PANEL: '9eda24187ea47abe335d875684f76ca6b252456a9208d45db5b471d206d715d0',
    TRADES: '974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a',
}
NAV_COMPONENTS = ('cash_micro', 'pending_micro', 'rights_micro', 'equity_micro')
PANEL_FIELDS = ('model', 'date', 'step', 'source', *NAV_COMPONENTS, 'nav_micro', 'scope')
TRADE_FIELDS = ('model', 'signal', 'execution', 'security_id', 'held', 'signed_qty', 'mark_cents', 'limit_cents',
                'price_cents', 'commission_micro', 'scope')
TRADE_INTS = ('held', 'signed_qty', 'mark_cents', 'limit_cents', 'price_cents', 'commission_micro')
SIGNAL_EXECUTION = {'2019-12-31': '2020-01-02', '2020-01-31': '2020-02-03'}
ANCHORS = {0: '2019-12-31', 1: '2020-01-02', 21: '2020-01-31', 22: '2020-02-03', 40: '2020-02-28'}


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


def iso_date(text, key):
    try:
        value = date.fromisoformat(text)
    except (ValueError, TypeError) as error:
        raise Stop('invalid date in the prepared input', key) from error
    require(value.isoformat() == text, 'date is not in ISO format', key)
    return text


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}

    def table(self, rel, fields):
        key = {'path': rel}
        require(rel in PINS, 'path outside pinned R50 inputs', key)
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


def read_panel(rows):
    by_model = {model: {} for model in MODELS}
    for row in rows:
        key = {name: row[name] for name in ('model', 'step', 'date')}
        model = row['model']
        step = integer(row['step'], key)
        session = iso_date(row['date'], key)
        require(model in by_model and 0 <= step <= 40 and step not in by_model[model] and row['scope'] == SCOPE,
                'invalid or duplicate panel key', key)
        expected_source = 'R25' if step <= 22 else 'R33'
        require(row['source'] == expected_source, 'panel source differs from prepared interval', key)
        amounts = {name: integer(row[name], key) for name in (*NAV_COMPONENTS, 'nav_micro')}
        require(sum(amounts[name] for name in NAV_COMPONENTS) == amounts['nav_micro'] > 0,
                'panel NAV does not reconcile to its components', key)
        by_model[model][step] = {**row, **amounts, 'step': step, 'date': session}
    require(all(set(steps) == set(range(41)) for steps in by_model.values()), 'panel step coverage differs from R50')
    sessions = [by_model['H'][step]['date'] for step in range(41)]
    require(sessions == sorted(set(sessions)) and all(sessions[step] == day for step, day in ANCHORS.items()),
            'panel dates differ from R50 anchors')
    for model in MODELS:
        steps = by_model[model]
        require([steps[step]['date'] for step in range(41)] == sessions and steps[0]['nav_micro'] == 100_000_000_000,
                'book dates or initial NAV differ from the prepared panel', {'model': model})
    return by_model, {day: step for step, day in enumerate(sessions)}


def read_trades(rows, step_by_date):
    by_key = {}
    for row in rows:
        model, signal, execution, sid = (row[field] for field in ('model', 'signal', 'execution', 'security_id'))
        key = {'model': model, 'execution': execution, 'security_id': sid}
        require(model in MODELS and sid and SIGNAL_EXECUTION.get(signal) == execution and
                signal in step_by_date and execution in step_by_date and row['scope'] == SCOPE,
                'trade outside either prepared signal', key)
        identity = model, execution, sid
        require(identity not in by_key, 'duplicate prepared execution', key)
        values = {name: integer(row[name], key) for name in TRADE_INTS}
        q, price, limit = (values[field] for field in ('signed_qty', 'price_cents', 'limit_cents'))
        require(q != 0 and min(values['mark_cents'], price, limit) > 0 and
                values['held'] >= 0 and values['held'] + q >= 0 and (price <= limit if q > 0 else price >= limit),
                'quantity, prices or limit do not reconcile for execution', key)
        require(values['commission_micro'] == abs(q) * price * COMMISSION_MICRO_PER_CENT,
                'saved commission does not match the rate used for the limit reserve', key)
        by_key[identity] = {**row, **values, 'step': step_by_date[execution]}
    require(len(by_key) == 64, 'prepared execution count differs from R50')
    return sorted(by_key.values(), key=lambda row: (row['step'], MODELS.index(row['model']), row['security_id']))


def read_inputs(sources):
    kit = sources.table(KIT, ('path', 'sha256'))
    require(len(kit) == len({row['path'] for row in kit}) == 16, 'unexpected input inventory coverage', {'path': KIT})
    panel, step_by_date = read_panel(sources.table(PANEL, PANEL_FIELDS))
    trades = read_trades(sources.table(TRADES, TRADE_FIELDS), step_by_date)
    return panel, trades
