"""Закрепленные данные решения и сверка сохраненных векторов R40"""

import hashlib
import types
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from shock import USD_SCALE, unit_loss


BASE = 'a8926fcf38994a66a32df99507f459d7e969d85c'
SIGNAL = '2020-02-28'
MODELS = ('H', 'B', 'M')
DECISION = 'research/hq_reviews/r39/inputs/decision.csv'
BEFORE = 'research/hq_reviews/r38/results/sol_1/output/issues.csv'
LIMITS = 'research/hq_reviews/r40/inputs/limits.csv'
COMBINED = 'research/hq_reviews/r40/inputs/combined.csv'
WITNESSES = 'research/hq_reviews/r40/results/terra_a/output/witnesses.csv'
R39_SOURCE = 'research/hq_reviews/r39/results/terra_a/source.py'
PINS = {
    DECISION: 'cf4dff8e817f01f721186e4c98ea2bb33e5ccdc64b2f15a027da24ac13cab76a',
    BEFORE: 'c25cc04276cb98f38050746ff91912f2c8e0954f19fced4bb9de63c3ac636877',
    LIMITS: '6a2cc6ed640d3bbdb8fcb97a8edc25867276b627b64a07fafcecde458f775dac',
    COMBINED: 'c1fe4c22de72f8d31c60baa8cdfde799b6704923c7df0ea7ec51ea4a7e289cb0',
    WITNESSES: '365ddb95bf4aef1c639a34dcf90deb76098cfa69198b86667477506f8bc01d69',
    R39_SOURCE: 'f7c4bb36c56ef240d72ab2763d91a827b65914b163ff1598a7d268266b82f20f',
}
LIMIT_FIELDS = ('model', 'signal', 'price', 'scope', 'authorization', 'submission', 'full80_usd', 'full10_usd',
                'worst80_usd', 'worst10_usd', 'worst10_security_id', 'reserve_usd', 'unused_usd',
                'full10_security_id', 'full_nav_usd', 'full_equity_usd', 'full_settled_usd', 'full_unsettled_usd',
                'rights_usd', 'min_nav_usd', 'holds80_all', 'holds10_all', 'cash_status', 'nav_status')
COMBINED_FIELDS = ('model', 'turnover_usd', 'loss_cap_usd', 'exact_guarantee_usd', 'sufficient_bound_usd',
                   'full10_security_id', 'loss_to_10_usd', 'floor80_usd', 'floor10_usd', 'guarantee_full_within_cap',
                   'actual_execution')
WITNESS_FIELDS = ('model', 'signal', 'side', 'witness', 'security_id', 'trade_side', 'quantity', 'mark_usd', 'limit_usd',
                  'first_level_shares', 'second_level_shares', 'first_notional_usd', 'loss_usd_exact',
                  'group_notional_usd', 'group_loss_usd_exact', 'group_limit_usd_exact', 'passes', 'actual_depth',
                  'execution', 'authorization')
WITNESS_RESULTS = {'minimum': True, 'max_failure': False, 'guarantee': True,
                   'ambiguity_pass': True, 'ambiguity_fail': False}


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
        require(rel in PINS, 'path is not an allowed input', {'path': str(rel)})
        path = self.root / rel
        try:
            require(path.resolve() == path, 'input path follows symlink', {'path': rel})
            raw = path.read_bytes()
        except (OSError, RuntimeError) as error:
            raise Stop('input unavailable', {'path': rel}) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], 'input SHA mismatch', {'path': rel})
        self.hashes[rel] = digest
        return raw


def indexed(rows, fields):
    index = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(key not in index, 'duplicate rows', dict(zip(fields, key)))
        index[key] = row
    return index


def money(value):
    """Точная сумма в миллионных долях USD, включая дроби свидетелей R40"""
    try:
        units = Fraction(value) * USD_SCALE
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise Stop('malformed exact money') from error
    require(units.denominator == 1 and units >= 0, 'amount is outside the nonnegative USD grid')
    return units.numerator


def decision_orders(prior, positions, decision):
    before = {}
    for key, row in indexed(positions, ('model', 'signal', 'security_id')).items():
        identity = dict(zip(('model', 'signal', 'security_id'), key))
        model, signal, security_id = key
        require(signal == SIGNAL and security_id and security_id == security_id.strip(), 'invalid BEFORE key', identity)
        require((row['scope'], row['authorization'], row['submission']) == ('CONDITIONAL', 'NOT_GRANTED', 'STOP')
                and row['active'] in ('True', 'False'), 'invalid BEFORE status', identity)
        held = prior.integer(row['shares'], 'BEFORE shares', identity)
        require(held >= 0, 'BEFORE position is short', identity)
        before[key] = {**identity, 'held': held, 'mark': prior.mark_cents(row['mark_usd'], identity),
                       'active': row['active'] == 'True'}
    require(Counter(key[0] for key in before) == {'H': 20, 'B': 19, 'M': 20}, 'incomplete BEFORE coverage')
    package = prior.prepare_rows(before, decision)
    orders = {(r['model'], r['signal'], r['security_id']): r for r in package if r['change'] != 0}
    require(Counter(key[0] for key in orders) == {'H': 13, 'B': 14, 'M': 14}, 'incomplete nonzero decision coverage')
    for order in orders.values():
        order['quantity'] = abs(order['change'])
        order['unit_loss'] = unit_loss(order['side'], order['mark'], order['limit'])
    return len(package), orders


def book_totals(orders, combined, limits):
    totals = indexed(combined, ('model',))
    nav = indexed(limits, ('model', 'signal', 'price'))
    require(set(totals) == {(m,) for m in MODELS}, 'incomplete R40 turnover coverage')
    require(set(nav) == {(m, SIGNAL, p) for m in MODELS for p in ('MARK', 'LIMIT')}, 'incomplete R40 limits coverage')
    books = {}
    for model in MODELS:
        key = {'model': model, 'signal': SIGNAL}
        rows = [r for (m, _, _), r in orders.items() if m == model]
        turnover_cents = sum(r['quantity'] * r['mark'] for r in rows)
        turnover = turnover_cents * 10_000
        cap = turnover_cents * 10
        full_loss = sum(r['quantity'] * r['unit_loss'] for r in rows)
        saved = totals[(model,)]
        require(saved['actual_execution'] == 'UNKNOWN' and money(saved['turnover_usd']) == turnover and
                money(saved['loss_cap_usd']) == cap, 'R40 turnover, cap or status differs', key)
        mark, limit = (nav[(model, SIGNAL, p)] for p in ('MARK', 'LIMIT'))
        for row in (mark, limit):
            require((row['scope'], row['authorization'], row['submission']) == ('CONDITIONAL', 'NOT_GRANTED', 'STOP'),
                    'R40 limits status differs', key)
        require(money(mark['full_equity_usd']) == money(limit['full_equity_usd']) and
                money(mark['full_nav_usd']) - money(limit['full_nav_usd']) == full_loss,
                'R40 full MARK minus LIMIT differs', key)
        books[model] = {'turnover': turnover, 'cap': cap, 'full_loss': full_loss}
    return books


def verify_witnesses(prior, rows, orders, books):
    groups = defaultdict(list)
    observed = indexed(rows, ('model', 'signal', 'witness', 'security_id'))
    for (model, signal, witness, security_id), row in observed.items():
        key = {'model': model, 'signal': signal, 'witness': witness, 'security_id': security_id}
        order_key = (model, signal, security_id)
        require(order_key in orders and row['side'] == 'ALL' and witness in WITNESS_RESULTS, 'unexpected R40 witness key', key)
        order = orders[order_key]
        k, x, quantity = (prior.integer(row[field], field, key) for field in
                          ('first_level_shares', 'second_level_shares', 'quantity'))
        require((row['actual_depth'], row['execution'], row['authorization']) == ('UNKNOWN', 'UNKNOWN', 'NOT_GRANTED'),
                'R40 witness status differs', key)
        require(row['trade_side'] == order['side'] and min(k, x) >= 0 and k + x == quantity == order['quantity'] and
                prior.mark_cents(row['mark_usd'], key) == order['mark'] and
                prior.mark_cents(row['limit_usd'], key) == order['limit'], 'R40 witness price or quantity differs', key)
        notional, loss = k * order['mark'] * 10_000, x * order['unit_loss']
        require(money(row['first_notional_usd']) == notional and money(row['loss_usd_exact']) == loss,
                'R40 witness contribution differs', key)
        groups[model, witness].append((security_id, notional, loss, row))
    require(set(groups) == {(m, name) for m in MODELS for name in WITNESS_RESULTS}, 'incomplete R40 witness coverage')
    depths = {}
    for (model, name), items in groups.items():
        key = {'model': model, 'witness': name}
        cap = books[model]['cap']
        require({sid for sid, _, _, _ in items} == {sid for m, _, sid in orders if m == model}, 'incomplete R40 witness vector', key)
        depth = sum(value for _, value, _, _ in items)
        total_loss = sum(value for _, _, value, _ in items)
        passed = total_loss <= cap
        require(passed == WITNESS_RESULTS[name], 'R40 witness outcome differs', key)
        for _, _, _, row in items:
            require((money(row['group_notional_usd']), money(row['group_loss_usd_exact']), money(row['group_limit_usd_exact']),
                     row['passes']) == (depth, total_loss, cap, str(passed).upper()), 'R40 witness group totals differ', key)
        depths[model, name] = depth
    for model in MODELS:
        require(depths[model, 'minimum'] <= depths[model, 'ambiguity_pass'] == depths[model, 'ambiguity_fail']
                <= depths[model, 'max_failure'] < depths[model, 'guarantee'], 'R40 witness depth order differs', {'model': model})
    return len(groups), len(observed)


def read_inputs(root):
    locked = Locked(root)
    prior = types.ModuleType('r41_pinned_r39_source')
    exec(compile(locked.read(R39_SOURCE), R39_SOURCE, 'exec'), prior.__dict__)
    try:
        positions = prior.csv_rows(locked.read(BEFORE), prior.POSITION_FIELDS, before_only=True)
        decision = prior.csv_rows(locked.read(DECISION), prior.TRIAL_FIELDS)
        combined = prior.csv_rows(locked.read(COMBINED), COMBINED_FIELDS)
        limits = prior.csv_rows(locked.read(LIMITS), LIMIT_FIELDS)
        witnesses = prior.csv_rows(locked.read(WITNESSES), WITNESS_FIELDS)
        package_count, orders = decision_orders(prior, positions, decision)
        books = book_totals(orders, combined, limits)
        vector_count, witness_count = verify_witnesses(prior, witnesses, orders, books)
    except prior.Stop as error:
        raise Stop(str(error), error.key) from error
    info = {'decision_rows': package_count, 'nonzero_rows': len(orders), 'r40_witness_vectors_checked': vector_count,
            'r40_witness_security_rows_checked': witness_count}
    return orders, books, info, dict(locked.hashes)
