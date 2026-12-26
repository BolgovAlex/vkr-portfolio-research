"""Закрепленные номинальные цены, права и декабрьские медианы"""

import csv
import hashlib
import io
import json
import re
from datetime import date
from fractions import Fraction
from math import isfinite
from pathlib import Path


BASE = 'da81ed8664120de9f526e0b257d3557efb3823b6'
SCOPE = 'PREFIX_R25_R33'
MODELS = ('H', 'B', 'M')
PAIRS = (('B', 'H'), ('H', 'M'), ('B', 'M'))
MICRO_PER_CENT = 10_000
FEE_MICRO_PER_CENT = 3
ENTRY_DAY = '2020-01-02'
JAN_DAY = '2020-01-31'
END_DAY = '2020-02-03'
REL = 'research/hq_reviews/r53/inputs'
KIT = f'{REL}/kit.csv'
ASSETS = f'{REL}/assets.csv'
PORTFOLIO = f'{REL}/portfolio.csv'
FORECAST = 'research/hq_reviews/r21/market/2019-12-31/forecast.json'
PINS = {
    KIT: '2b06005d68359a726dba26e7498acab75b3661b7ec3286c19339106cbc5ef419',
    ASSETS: '14650dc54e2bac1c120b722b0e9061b835858461e338f56e47c74e8926cc6666',
    PORTFOLIO: 'af04edc3346b5569ee2f556d6f2a0176c0f540ecc59bdbd2e33c05f7ad42c7a4',
    FORECAST: '376a8317e39bb1eb373835ef04998465d18eac6eff5488e2d49fe229aac58038',
}
ASSET_FIELDS = ('index0', 'security_id', 'symbol', 'mark_cents', 'entry_cents', 'jan_cents', 'end_cents',
                'ex', 'amount_micro', 'scheduled', 'scope')
POSITION_FIELDS = ('model', 'security_id', 'index0', 'shares', 'fee_micro', 'limit_cents', 'scope')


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
        parsed = date.fromisoformat(text)
    except (ValueError, TypeError) as error:
        raise Stop('invalid event date', key) from error
    require(parsed.isoformat() == text, 'event date must be in ISO format', key)
    return text


class Sources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes: dict[str, str] = {}

    def pinned(self, rel):
        key = {'path': rel}
        require(rel in PINS, 'path outside pinned Sol 4 inputs', key)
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
        key = {'path': rel}
        try:
            reader = csv.DictReader(io.StringIO(self.pinned(rel).decode('utf-8-sig'), newline=''), strict=True)
            require(tuple(reader.fieldnames or ()) == fields, 'unexpected CSV header', key)
            rows = list(reader)
        except (UnicodeError, csv.Error) as error:
            raise Stop('invalid input CSV', key) from error
        require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                'invalid row width', key)
        return rows

    def forecast(self):
        try:
            return json.loads(self.pinned(FORECAST))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise Stop('invalid forecast JSON', {'path': FORECAST}) from error


def parse_assets(rows):
    by_id = {}
    indices = set()
    for row in rows:
        sid, symbol = row['security_id'], row['symbol']
        key = {'security_id': sid}
        n = integer(row['index0'], key)
        require(sid and symbol and sid not in by_id and n not in indices and row['scope'] == SCOPE,
                'invalid or duplicate asset', key)
        prices = {f: integer(row[f], key) for f in ('mark_cents', 'entry_cents', 'jan_cents', 'end_cents')}
        require(min(prices.values()) > 0, 'nonpositive price', key)
        ex = row['ex']
        amount = 0
        if ex:
            ex = iso_date(ex, key)
            scheduled = iso_date(row['scheduled'], key)
            amount = integer(row['amount_micro'], key)
            require(ENTRY_DAY <= ex <= END_DAY and ex <= scheduled and amount > 0,
                    'event outside approved interval or amount missing', key)
        else:
            require(not row['scheduled'] and not row['amount_micro'], 'event fields without ex date', key)
        by_id[sid] = {'security_id': sid, 'symbol': symbol, 'index0': n, **prices, 'ex': ex, 'amount_micro': amount}
        indices.add(n)
    require(len(by_id) == 16 and indices == set(range(16)) and sum(bool(row['ex']) for row in by_id.values()) == 5,
            'asset or event coverage differs from R53')
    return by_id


def parse_portfolio(rows, assets):
    by_key = set()
    purchases = []
    for row in rows:
        model, sid = row['model'], row['security_id']
        key = {'model': model, 'security_id': sid}
        identity = model, sid
        require(model in MODELS and sid in assets and identity not in by_key and row['scope'] == SCOPE,
                'invalid or duplicate position', key)
        by_key.add(identity)
        asset = assets[sid]
        require(integer(row['index0'], key) == asset['index0'], 'portfolio index differs from asset', key)
        shares, fee = (integer(row[field], key) for field in ('shares', 'fee_micro'))
        require(shares >= 0 and fee == FEE_MICRO_PER_CENT * shares * asset['entry_cents'],
                'quantity or original commission does not reconcile', key)
        if shares:
            limit = integer(row['limit_cents'], key)
            require(limit >= asset['entry_cents'], 'saved entry price exceeds limit', key)
            purchases.append({**asset, 'model': model, 'shares': shares, 'fee_micro': fee, 'limit_cents': limit})
        else:
            require(not row['limit_cents'], 'limit without saved purchase', key)
    require(by_key == {(m, sid) for m in MODELS for sid in assets} and len(purchases) == 30,
            'portfolio or purchase coverage differs from R53')
    return sorted(purchases, key=lambda row: (MODELS.index(row['model']), row['index0']))


def binary64(value, key):
    if type(value) is int:
        return Fraction(value)
    if type(value) is float and isfinite(value):
        return Fraction.from_float(value)
    raise Stop('invalid binary64 forecast node', key)


def forecast_medians(saved, assets):
    ids = [row['security_id'] for row in sorted(assets.values(), key=lambda row: row['index0'])]
    require(isinstance(saved, dict) and saved.get('signal') == '2019-12-31' and saved.get('ids') == ids,
            'forecast signal or column order differs from prepared assets', {'path': FORECAST})
    fore = saved.get('forecasts')
    if not isinstance(fore, dict) or set(fore) != {'history', 'boosted_market'}:
        raise Stop('forecast models missing', {'path': FORECAST})
    medians: dict[str, dict[str, Fraction]] = {sid: {} for sid in ids}
    for model, tag in (('history', 'HIST'), ('boosted_market', 'ML')):
        rows = fore[model]
        require(isinstance(rows, list) and len(rows) == len(ids), 'forecast coverage differs from 16 assets', {'model': tag})
        for sid, triple in zip(ids, rows, strict=True):
            key = {'model': tag, 'security_id': sid}
            require(isinstance(triple, list) and len(triple) == 3, 'forecast needs three quantile nodes', key)
            low, mid, high = (binary64(value, key) for value in triple)
            require(low <= mid <= high, 'forecast quantiles cross', key)
            medians[sid][tag] = mid
    return medians


def read_inputs(sources):
    kit = sources.table(KIT, ('path', 'sha256'))
    version_by_path = {row['path']: row['sha256'] for row in kit}
    require(len(kit) == len(version_by_path) == 10 and version_by_path.get(FORECAST) == PINS[FORECAST],
            'source inventory differs from R53', {'path': KIT})
    assets = parse_assets(sources.table(ASSETS, ASSET_FIELDS))
    purchases = parse_portfolio(sources.table(PORTFOLIO, POSITION_FIELDS), assets)
    medians = forecast_medians(sources.forecast(), assets)
    return assets, purchases, medians
