"""Закрепленные входы R40 и контроль границ чтения Terra A"""

import csv
import hashlib
import io
import types
from fractions import Fraction
from pathlib import Path

DECISION = 'research/hq_reviews/r39/inputs/decision.csv'
POSITIONS = 'research/hq_reviews/r38/results/sol_1/output/issues.csv'
DEPTH = 'research/hq_reviews/r40/inputs/depth.csv'
R39_SOURCE = 'research/hq_reviews/r39/results/terra_a/source.py'
R39_DEPTH = 'research/hq_reviews/r39/results/terra_a/depth.py'
PINS = {
    DECISION: 'cf4dff8e817f01f721186e4c98ea2bb33e5ccdc64b2f15a027da24ac13cab76a',
    POSITIONS: 'c25cc04276cb98f38050746ff91912f2c8e0954f19fced4bb9de63c3ac636877',
    DEPTH: '67df3a60864dc3d2b8babb6006aa2056be32769b8b810465eb4a295492190265',
    R39_SOURCE: 'f7c4bb36c56ef240d72ab2763d91a827b65914b163ff1598a7d268266b82f20f',
    R39_DEPTH: '00733db3eb40798df8f56d4be34ecfe52431fc55769e7bcd022445ce0979e42c',
}
POSITION_FIELDS = ('model', 'signal', 'scope', 'authorization', 'submission', 'case', 'security_id',
                   'active', 'shares', 'mark_usd', 'value_usd', 'weight', 'slack_10_usd')
DECISION_FIELDS = ('model', 'signal', 'security_id', 'cash_limited_signed')
DEPTH_FIELDS = ('model', 'signal', 'side', 'turnover_usd', 'minimum_usd', 'guarantee_usd', 'actual_depth',
                'status', 'reason', 'criterion_status', 'max_failure_usd', 'ambiguity_status', 'first_price',
                'second_price', 'fee_bps', 'loss_cap_bps', 'fee_basis', 'execution', 'actual_first_price',
                'slippage', 'authorization', 'package', 'left_states', 'right_states', 'half_state_budget',
                'ambiguity_pair_budget', 'ambiguity_depth_work_budget', 'ambiguity_depth_work_estimate', 'method',
                'compl_work', 'compl_budget', 'compl_depth_budget', 'necessary_bound_usd', 'sufficient_bound_usd')
MODELS = ('H', 'B', 'M')
SIDES = ('BUY', 'SELL', 'ALL')
SIGNAL = '2020-02-28'
NET = Fraction(9997, 10000)


class Stop(ValueError):
    status = 'STOP'

    def __init__(self, reason, key=None):
        super().__init__(str(reason))
        self.key = dict(key or {})


def require(condition, reason, key=None):
    if not condition:
        raise Stop(reason, key)


class Locked:
    """Проверить путь до чтения и SHA до использования"""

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


def exact_cents(value, key):
    try:
        amount = 100 * Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('value is not an exact amount', key) from error
    require(amount.denominator == 1 and amount >= 0, 'amount must be nonnegative exact cents', key)
    return amount.numerator


def source_module(locked, path, name):
    raw = locked.read(path)
    module = types.ModuleType(name)
    module.__file__ = str(locked.root / path)
    exec(compile(raw, path, 'exec'), module.__dict__)
    return module


def ceiling(value):
    return -((-value.numerator) // value.denominator)


def analytical_bounds(positions, normalized):
    """Оценки PLAN по крайним ставкам потерь без перебора векторов"""
    turnover = sum(row['Q'] * row['S'] for row in positions)
    if not positions:
        return {'turnover_cents': 0, 'necessary_cents': None, 'sufficient_cents': None}
    rates = [Fraction(row['weight'], row['S']) for row in normalized]
    low, high = min(rates), max(rates)
    cap = 10 * turnover
    necessary = max(0, ceiling(Fraction(turnover) - cap / low)) if low else 0
    sufficient = max(0, ceiling(Fraction(turnover) - cap / high)) if high else 0
    return {'turnover_cents': turnover, 'necessary_cents': necessary, 'sufficient_cents': sufficient}


def read_inputs(root):
    locked = Locked(root)
    source39 = source_module(locked, R39_SOURCE, 'r40_pinned_r39_source')
    depth39 = source_module(locked, R39_DEPTH, 'r40_pinned_r39_depth')
    raw_before = csv_rows(locked.read(POSITIONS), POSITION_FIELDS, before_only=True)
    decision = csv_rows(locked.read(DECISION), DECISION_FIELDS)
    depth_rows = csv_rows(locked.read(DEPTH), DEPTH_FIELDS)
    before = {}
    for row in raw_before:
        key = (row['model'], row['signal'], row['security_id'])
        identity = dict(zip(('model', 'signal', 'security_id'), key))
        require(row['model'] in MODELS and row['signal'] == SIGNAL and row['security_id'] and
                row['security_id'] == row['security_id'].strip(), 'invalid BEFORE key', identity)
        require(key not in before, 'duplicate BEFORE key', identity)
        require(row['scope'] == 'CONDITIONAL' and row['authorization'] == 'NOT_GRANTED' and
                row['submission'] == 'STOP' and row['active'] in ('True', 'False'), 'BEFORE status differs', identity)
        try:
            held = source39.integer(row['shares'], 'BEFORE shares', identity)
            mark = source39.mark_cents(row['mark_usd'], identity)
        except ValueError as error:
            raise Stop(str(error), getattr(error, 'key', identity)) from error
        require(held >= 0, 'BEFORE position is short', identity)
        before[key] = {'model': row['model'], 'signal': row['signal'], 'security_id': row['security_id'],
                       'active': row['active'] == 'True', 'held': held, 'mark': mark}
    require(len(before) == 59 and {m: sum(k[0] == m for k in before) for m in MODELS} == {'H': 20, 'B': 19, 'M': 20},
            'BEFORE coverage differs')
    try:
        package = source39.prepare_rows(before, decision)
    except ValueError as error:
        raise Stop(str(error), getattr(error, 'key', {})) from error
    require({m: sum(r['model'] == m and r['side'] != 'ZERO' for r in package) for m in MODELS} == {'H': 13, 'B': 14, 'M': 14},
            'decision nonzero coverage differs')
    keyed = {}
    for row in depth_rows:
        key = (row['model'], row['side'])
        identity = {'model': row['model'], 'signal': row['signal'], 'side': row['side']}
        require(row['model'] in MODELS and row['side'] in SIDES and row['signal'] == SIGNAL, 'invalid R39 depth key', identity)
        require(key not in keyed, 'duplicate R39 depth key', identity)
        require(row['actual_depth'] == row['execution'] == row['actual_first_price'] == row['slippage'] == 'UNKNOWN' and
                row['authorization'] == 'NOT_GRANTED' and row['criterion_status'] == 'APPLICABLE' and
                row['first_price'] == 'SIGNAL_MARK' and row['second_price'] == 'SIDE_LIMIT' and
                row['fee_bps'] == '3' and row['loss_cap_bps'] == '10' and
                row['fee_basis'] == 'ACTUAL_SPLIT_NOTIONAL' and row['package'] == 'INPUT_ROWS',
                'R39 depth assumptions or source status differ', identity)
        if row['side'] == 'ALL':
            require(row['status'] == 'UNKNOWN' and row['reason'] == 'RESOURCE_LIMIT' and
                    row['minimum_usd'] == row['max_failure_usd'] == row['guarantee_usd'] == 'UNKNOWN' and
                    row['compl_work'] == row['compl_budget'] == '25000000' and row['compl_depth_budget'] == '64000000',
                    'R39 ALL source must remain unknown', identity)
        else:
            require(row['status'] == 'OK', 'R39 side source not known', identity)
        group = source39.group_rows(package, row['model'], row['side'])
        normalized = depth39._normalize(group, NET)
        bounds = analytical_bounds(group, normalized)
        require(exact_cents(row['turnover_usd'], identity) == bounds['turnover_cents'] and
                exact_cents(row['necessary_bound_usd'], identity) == bounds['necessary_cents'] and
                exact_cents(row['sufficient_bound_usd'], identity) == bounds['sufficient_cents'],
                'R39 turnover or analytical bounds differ', identity)
        if row['side'] != 'ALL':
            minimum, failure, guarantee = (exact_cents(row[name], identity) for name in ('minimum_usd', 'max_failure_usd', 'guarantee_usd'))
            require(bounds['necessary_cents'] <= minimum <= guarantee <= bounds['turnover_cents'] and
                    failure < bounds['sufficient_cents'] and failure < guarantee, 'R39 exact bounds contradict PLAN', identity)
        keyed[key] = {'source': row, 'positions': group, 'bounds': bounds}
    require(set(keyed) == {(m, s) for m in MODELS for s in SIDES}, 'R39 depth coverage differs')
    return package, keyed, dict(locked.used)
