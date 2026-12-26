"""Проверка закрепленной сетки, бюджетов и 41 строки R41"""

import csv
import hashlib
import io
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from cost import USD_SCALE, loss


BASE = '263f830b318ed8c0155169284b3bd0b0b9a09baf'
MODELS = ('H', 'B', 'M')
GRID = 'research/hq_reviews/r42/inputs/common.csv'
CAPS = 'research/hq_reviews/r40/inputs/combined.csv'
SHOCKS = 'research/hq_reviews/r41/results/sol_4/output/shocks.csv'
PINS = {
    GRID: '68a7f336f631bcfbfebafbc7da1e492f09f63e0153cdc9d0e6a83497eed1f726',
    CAPS: 'c1fe4c22de72f8d31c60baa8cdfde799b6704923c7df0ea7ec51ea4a7e289cb0',
    SHOCKS: 'e2a8258477d56fa0e3c9edca13e2d2f4a33e8ffa76dc095e641072f9ecd810e5',
}
GRID_FIELDS = ('security_id', 'trade_side', 'depth_shares', 'unit_loss_usd', 'H_shares', 'H_loss_usd',
               'B_shares', 'B_loss_usd', 'M_shares', 'M_loss_usd')
CAP_FIELDS = ('model', 'turnover_usd', 'loss_cap_usd', 'exact_guarantee_usd', 'sufficient_bound_usd',
              'full10_security_id', 'loss_to_10_usd', 'floor80_usd', 'floor10_usd', 'guarantee_full_within_cap', 'actual_execution')
SHOCK_FIELDS = ('model', 'security_id', 'trade_side', 'quantity', 'unit_loss_usd', 'cap_usd', 'max_loss_usd',
                'first_fail_shares', 'last_pass_loss_usd', 'first_fail_loss_usd')


class Stop(ValueError):
    status = 'STOP'

    def __init__(self, reason, key=None):
        super().__init__(reason)
        self.key = key or {}


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


class DepthGrid(NamedTuple):
    shares: tuple[int, ...]
    unit: int
    losses: tuple[tuple[int, ...], ...]


def checked_table(root, rel, columns):
    require(rel in PINS, 'path is not an allowed input', {'path': str(rel)})
    path = root / rel
    try:
        require(path.resolve() == path, 'input path follows symlink', {'path': rel})
        raw = path.read_bytes()
    except (OSError, RuntimeError) as error:
        raise Stop('input unavailable', {'path': rel}) from error
    digest = hashlib.sha256(raw).hexdigest()
    require(digest == PINS[rel], 'input SHA mismatch', {'path': rel})
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        require(tuple(reader.fieldnames or ()) == columns, 'invalid CSV header', {'path': rel})
        rows = list(reader)
    except (csv.Error, UnicodeError) as error:
        raise Stop('malformed CSV', {'path': rel}) from error
    require(rows and all(None not in row and all(isinstance(v, str) for v in row.values()) for row in rows),
            'empty or malformed CSV', {'path': rel})
    return rows, digest


def amount(value, key):
    try:
        exact = USD_SCALE * Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('invalid exact USD amount', key) from error
    require(exact >= 0 and exact.denominator == 1, 'amount is outside the nonnegative USD grid', key)
    return exact.numerator


def whole(value, key):
    require(value.isascii() and value.isdecimal(), 'invalid nonnegative share count', key)
    try:
        return int(value)
    except ValueError as error:
        raise Stop('invalid nonnegative share count', key) from error


def read_caps(rows):
    caps = {}
    for row in rows:
        model = row['model']
        key = {'model': model, 'path': CAPS}
        require(model in MODELS and model not in caps, 'invalid or duplicate book cap', key)
        require(row['actual_execution'] == 'UNKNOWN', 'execution status differs', key)
        turnover, cap = (amount(row[name], key) for name in ('turnover_usd', 'loss_cap_usd'))
        require(turnover > 0 and 1000 * cap == turnover, 'cap differs from 10 bps of turnover', key)
        caps[model] = cap
    require(set(caps) == set(MODELS), 'incomplete book cap coverage', {'path': CAPS})
    return caps


def read_order_terms(rows, caps):
    orders = defaultdict(dict)
    seen = set()
    for row in rows:
        model, sid, side = (row[field] for field in ('model', 'security_id', 'trade_side'))
        key = {'model': model, 'security_id': sid, 'trade_side': side, 'path': SHOCKS}
        require(model in caps and sid and sid == sid.strip() and side in ('BUY', 'SELL'), 'invalid shock key', key)
        require((model, sid) not in seen, 'duplicate shock key', key)
        seen.add((model, sid))
        quantity, unit = whole(row['quantity'], key), amount(row['unit_loss_usd'], key)
        require(quantity > 0 and unit > 0 and amount(row['cap_usd'], key) == caps[model] and
                amount(row['max_loss_usd'], key) == quantity * unit, 'R41 order terms differ', key)
        orders[sid, side][model] = (quantity, unit)
    require(Counter(model for model, _ in seen) == {'H': 13, 'B': 14, 'M': 14}, 'incomplete R41 decision coverage', {'path': SHOCKS})
    require(len(orders) == 19 and len({sid for sid, _ in orders}) == 19 and
            sum(len(sizes) > 1 for sizes in orders.values()) == 13, 'unexpected issue coverage', {'path': SHOCKS})
    return orders


def read_grid(rows, orders):
    require(len(rows) == 1681, 'unexpected depth row count', {'path': GRID})
    by_issue = defaultdict(dict)
    for row in rows:
        sid, side = row['security_id'], row['trade_side']
        key = {'security_id': sid, 'trade_side': side, 'depth_shares': row['depth_shares']}
        require((sid, side) in orders, 'unknown grid issue or side', key)
        d = whole(row['depth_shares'], key)
        require(d not in by_issue[sid, side], 'duplicate depth key', key)
        unit = amount(row['unit_loss_usd'], key)
        terms = orders[sid, side]
        expected = tuple(terms[model][0] if model in terms else 0 for model in MODELS)
        shares = tuple(whole(row[model + '_shares'], key) for model in MODELS)
        require(shares == expected and all(term[1] == unit for term in terms.values()) and d <= max(expected),
                'depth row quantities or unit loss differ from R41', key)
        values = tuple(amount(row[model + '_loss_usd'], key) for model in MODELS)
        require(values == tuple(loss(q, d, unit) for q in shares), 'depth row loss differs', key)
        by_issue[sid, side][d] = values
    require(set(by_issue) == set(orders), 'incomplete grid issue coverage', {'path': GRID})
    grids = {}
    for issue, levels in sorted(by_issue.items()):
        terms = orders[issue]
        quantities = tuple(terms[m][0] if m in terms else 0 for m in MODELS)
        unit = next(iter(terms.values()))[1]
        require(len(levels) == max(quantities) + 1, 'incomplete depth grid', {'security_id': issue[0], 'trade_side': issue[1]})
        # Уникальные глубины в пределах 0..max с полным числом ключей образуют всю сетку
        grids[issue] = DepthGrid(quantities, unit, tuple(levels[d] for d in range(len(levels))))
    return grids


def read_inputs(root):
    root = Path(root).resolve()
    cap_rows, cap_sha = checked_table(root, CAPS, CAP_FIELDS)
    shock_rows, shock_sha = checked_table(root, SHOCKS, SHOCK_FIELDS)
    grid_rows, grid_sha = checked_table(root, GRID, GRID_FIELDS)
    caps = read_caps(cap_rows)
    orders = read_order_terms(shock_rows, caps)
    return read_grid(grid_rows, orders), caps, {CAPS: cap_sha, SHOCKS: shock_sha, GRID: grid_sha}
