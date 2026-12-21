#!/usr/bin/env python3
"""R24 Terra A: exact shared-liquidity pools and fixed cross-role controls."""
import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

RADII = ('0', '1', '10', '100', 'LIMIT')
MODES = ('FULL_CAP', 'FREE_CAP')
MODELS = ('H', 'B', 'M')
EXECUTIONS = {'2019-12-31': '2020-01-02', '2020-01-31': '2020-02-03'}
EXPECTED_ORDERS = {'2020-01-02': 30, '2020-02-03': 37}
RATE = Fraction(3, 10000)


class Stop(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Stop(reason)


def rational(value):
    require(not isinstance(value, float), 'floating-point input')
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError):
        raise Stop('invalid rational input') from None


def fmt(value):
    if value is None:
        return ''
    if isinstance(value, Fraction):
        return str(value.numerator) if value.denominator == 1 else f'{value.numerator}/{value.denominator}'
    return str(value)


def side_sign(side):
    require(side in ('BUY', 'SELL'), 'invalid side')
    return 1 if side == 'BUY' else -1


def permitted_width(price, limit, side, radius):
    price, limit = rational(price), rational(limit)
    sign = side_sign(side)
    require(price > 0 and limit > 0 and sign * (limit-price) >= 0, 'invalid price or limit')
    require(str(radius) in RADII, 'invalid radius')
    available = sign * (limit - price)
    return available if str(radius) == 'LIMIT' else min(available, rational(radius) * price / 10000)


def control(qty, capacity, price, limit, side, radius):
    require(type(qty) is int and qty >= 0 and type(capacity) is int and capacity >= 0,
            'invalid order or capacity')
    price = rational(price)
    width = permitted_width(price, limit, side, radius)
    q = min(qty, capacity)
    walk = max(0, q - capacity // 2) * width
    gross = q * price + side_sign(side) * walk
    require(gross >= 0, 'negative gross')
    return q, walk, gross, RATE * gross


def validate_ladder(prices, price, limit, side):
    price, limit = rational(price), rational(limit)
    permitted_width(price, limit, side, 'LIMIT')
    sign = side_sign(side)
    last = Fraction(0)
    for value in prices:
        offset = sign * (rational(value) - price)
        require(last <= offset <= sign * (limit - price), 'ladder order or limit')
        last = offset


def load_rebuilder():
    path = Path(__file__).with_name('source_rebuild.py')
    spec = importlib.util.spec_from_file_location('r24_terra_a_sources', path)
    require(spec is not None and spec.loader is not None, 'source module unavailable')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def trusted_order_keys(input_dir):
    """Use the already SHA-admitted R24 order roster only as an identity inventory."""
    with (input_dir / 'orders.csv').open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f, strict=True)
        required = {'execution','signal','security_id','side','model'}
        require(reader.fieldnames is not None and required.issubset(reader.fieldnames), 'order roster schema')
        records = list(reader)
    keys = []
    for row in records:
        require(row['model'] in MODELS and row['side'] in ('BUY','SELL') and
                EXECUTIONS.get(row['signal']) == row['execution'] and bool(row['security_id']),
                'order roster identity')
        keys.append((row['execution'],row['security_id'],row['side'],row['model']))
    require(len(keys) == 67 and len(set(keys)) == 67, 'order roster count/duplicates')
    require(Counter(k[0] for k in keys) == EXPECTED_ORDERS, 'order roster dates')
    require(len({k[:3] for k in keys}) == 32, 'order roster pool count')
    return set(keys)


def compare_order_keys(trusted, orders):
    observed, bad_dates = [], set()
    for order in orders:
        key = (order.get('execution'),order.get('security_id'),order.get('side'),order.get('model'))
        if key[0] not in EXPECTED_ORDERS or not key[1] or key[2] not in ('BUY','SELL') or key[3] not in MODELS:
            bad_dates.update(EXPECTED_ORDERS)
        else:
            observed.append(key)
    counts = Counter(observed)
    affected = {key[:3] for key, n in counts.items() if n != 1}
    affected.update(key[:3] for key in trusted.symmetric_difference(counts))
    return affected, bad_dates


def make_pools(orders, unsafe_pools, unsafe_dates):
    grouped = defaultdict(list)
    for order in orders:
        if order['execution'] in EXPECTED_ORDERS and order['side'] in ('BUY','SELL'):
            grouped[(order['execution'], order['security_id'], order['side'])].append(order)
    for key in unsafe_pools:
        if len(key) == 3 and key[0] in EXPECTED_ORDERS and key[2] in ('BUY','SELL'):
            grouped.setdefault(tuple(key), [])
    pools, diagnostics = [], []
    for key, group in sorted(grouped.items()):
        execution, security_id, side = key
        problems = []
        if execution in unsafe_dates:
            problems.append('DATE_INCOMPLETE')
        if key in unsafe_pools:
            problems.append('SOURCE_INCONSISTENT')
        if any(o.get('status') != 'OK' for o in group):
            problems.append('ORDER_UNKNOWN')
        model_counts = Counter(o.get('model') for o in group)
        by_model = {o['model']:o for o in group
                    if o.get('model') in MODELS and model_counts[o['model']] == 1}
        invalid_models, pairs = set(), set()
        for order in group:
            model = order.get('model')
            if model not in MODELS or model_counts[model] != 1:
                problems.append('DUPLICATE_OR_UNKNOWN_MODEL')
                invalid_models.add(model)
            if order.get('status') != 'OK':
                invalid_models.add(model)
                continue
            if type(order.get('qty')) is not int or order['qty'] <= 0:
                problems.append('INVALID_QUANTITY')
                invalid_models.add(model)
            try:
                close, limit = rational(order.get('close_usd')), rational(order.get('limit_usd'))
                permitted_width(close, limit, side, 'LIMIT')
                pairs.add((close, limit))
            except Stop:
                problems.append('INVALID_PRICE_OR_LIMIT')
                invalid_models.add(model)
        if len(pairs) != 1:
            problems.append('PRICE_OR_LIMIT_MISMATCH')
        if problems:
            reason = '|'.join(sorted(set(problems)))
            diagnostics.append(dict(scope='pool', key=list(key), reason=reason))
            quantities = {m: (by_model[m]['qty'] if m in by_model and m not in invalid_models
                              and by_model[m].get('status') == 'OK' else 'UNKNOWN') for m in MODELS}
            pools.append(dict(execution=execution, security_id=security_id, side=side,
                q_H=quantities['H'], q_B=quantities['B'], q_M=quantities['M'],
                N='', positive_sizes='', C='', L='', limit_radius_bp='',
                model_count=len(by_model), status='UNKNOWN', reason=reason))
            continue
        close, limit = next(iter(pairs))
        quantities = {m: by_model[m]['qty'] if m in by_model else 0 for m in MODELS}
        N = max(quantities.values())
        threshold = Fraction(10000) * side_sign(side) * (limit-close) / close
        sizes = sorted({q for q in quantities.values() if q > 0})
        pools.append(dict(execution=execution, security_id=security_id, side=side,
            q_H=quantities['H'], q_B=quantities['B'], q_M=quantities['M'], N=N,
            positive_sizes=';'.join(map(str, sizes)), C=close, L=limit,
            limit_radius_bp=threshold, model_count=len(by_model), status='OK', reason=''))
    return pools, diagnostics


def make_controls(orders, pools):
    index = {(p['execution'], p['security_id'], p['side']): p for p in pools if p['status'] == 'OK'}
    rows = []
    for order in orders:
        key = (order['execution'], order['security_id'], order['side'])
        if key not in index or order.get('status') != 'OK':
            continue
        pool = index[key]
        for radius in RADII:
            for mode in MODES:
                capacity = pool['N'] if mode == 'FULL_CAP' else pool['N'] // 2
                q, walk, gross, fee = control(order['qty'], capacity, pool['C'], pool['L'], order['side'], radius)
                rows.append(dict(execution=key[0], security_id=key[1], side=key[2], model=order['model'],
                    radius=radius, mode=mode, qty=order['qty'], capacity=capacity, filled=q,
                    walk_usd=walk, gross_usd=gross, fee_usd=fee))
    return sorted(rows, key=lambda row: tuple(str(row[k]) for k in
                  ('execution','security_id','side','model','radius','mode')))


def check_zero_controls(orders, pools, controls):
    """The archive fields are controls only, never the source of model gross/fee."""
    known = {(p['execution'],p['security_id'],p['side']) for p in pools if p['status'] == 'OK'}
    index = {(r['execution'],r['security_id'],r['side'],r['model']):r for r in controls
             if r['radius'] == '0' and r['mode'] == 'FULL_CAP'}
    errors = []
    for order in orders:
        pool = (order['execution'],order['security_id'],order['side'])
        if pool not in known or order.get('status') != 'OK':
            continue
        key = pool + (order['model'],)
        row = index.get(key)
        if (row is None or row['filled'] != order['qty'] or row['walk_usd'] != 0 or
                row['gross_usd'] != order['gross_usd'] or row['fee_usd'] != order['fee_usd']):
            errors.append(dict(scope='zero_control',key=list(key),reason='quantity/gross/fee mismatch'))
    return errors


def summarize(orders, pools, controls):
    tables = []
    control_index = {(x['execution'],x['security_id'],x['side'],x['model'],x['radius'],x['mode']):x
                     for x in controls}
    for execution in ('2020-01-02','2020-02-03','ALL'):
        select = lambda x: execution == 'ALL' or x['execution'] == execution
        group = [p for p in pools if select(p)]
        known = [p for p in group if p['status'] == 'OK']
        idx = {(p['execution'],p['security_id'],p['side']):p for p in known}
        present = [o for o in orders if select(o) and o.get('status') == 'OK' and
                   (o['execution'],o['security_id'],o['side']) in idx]
        threshold = lambda o: idx[(o['execution'],o['security_id'],o['side'])]['limit_radius_bp']
        changed = {}
        for mode in MODES:
            total = 0
            for o in present:
                k=(o['execution'],o['security_id'],o['side'],o['model'])
                total += control_index[k+('10',mode)]['walk_usd'] != control_index[k+('100',mode)]['walk_usd']
            changed[mode] = total
        tables.append(dict(execution=execution, pool_rows=len(group), known_pools=len(known),
            unknown_pools=len(group)-len(known), pools_multiple_positive_sizes=sum(';' in p['positive_sizes'] for p in known),
            pools_width_changes=sum(p['limit_radius_bp'] > 10 for p in known),
            pools_limit_reached_10_to_100=sum(10 < p['limit_radius_bp'] <= 100 for p in known),
            pools_limit_at_10=sum(p['limit_radius_bp'] == 10 for p in known),
            pools_limit_at_100=sum(p['limit_radius_bp'] == 100 for p in known),
            orders_known=len(present), orders_width_changes=sum(threshold(o) > 10 for o in present),
            orders_limit_reached_10_to_100=sum(10 < threshold(o) <= 100 for o in present),
            orders_limit_at_10=sum(threshold(o) == 10 for o in present),
            orders_limit_at_100=sum(threshold(o) == 100 for o in present),
            orders_walk_changes_full=changed['FULL_CAP'], orders_walk_changes_free=changed['FREE_CAP']))
    return tables


def write_csv(path, rows, header=None):
    if header is None:
        if not rows:
            return
        header = list(rows[0])
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=header, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({key: fmt(row.get(key)) for key in header})


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=fmt)+'\n', encoding='utf-8')


def audit(input_dir, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    require(not any(output_dir.iterdir()), 'output must be empty')
    source = load_rebuilder()
    try:
        recovered = source.reconstruct(input_dir)
    except source.AdmissionError as error:
        errors = [dict(scope='input',key='',reason=str(error))]
        write_json(output_dir/'stops.json',errors)
        print('STOP',str(error),file=sys.stderr)
        return False
    orders, positions, accounts = recovered['orders'], recovered['positions'], recovered['accounts']
    errors = list(recovered['errors'])
    unsafe_dates = set(recovered['unsafe_dates'])
    unsafe_pools = set(recovered['unsafe_pools'])
    try:
        trusted = trusted_order_keys(input_dir)
        affected, invalid_dates = compare_order_keys(trusted, orders)
        unsafe_pools.update(affected)
        unsafe_dates.update(invalid_dates)
        errors.extend(dict(scope='identity',key=list(key),reason='order roster and reconstruction differ')
                      for key in sorted(affected))
        if invalid_dates:
            errors.append(dict(scope='identity',key='',reason='unlocatable invalid order key'))
    except (Stop, OSError, csv.Error) as error:
        errors.append(dict(scope='input',key='orders.csv',reason=str(error)))
        unsafe_dates.update(EXPECTED_ORDERS)
    counts = Counter(o['execution'] for o in orders)
    for date, expected in EXPECTED_ORDERS.items():
        if counts[date] != expected:
            unsafe_dates.add(date)
            errors.append(dict(scope='date',key=date,reason=f'order count {counts[date]} expected {expected}'))
    if len(positions) != 106 or len(accounts) != 6:
        errors.append(dict(scope='input',key='positions/accounts',reason='position or account count'))
        if not unsafe_dates:
            unsafe_dates.update(EXPECTED_ORDERS)
    pools, pool_errors = make_pools(orders, unsafe_pools, unsafe_dates)
    errors.extend(pool_errors)
    if len(pools) != 32:
        errors.append(dict(scope='input',key='pools',reason=f'pool count {len(pools)} expected 32'))
        if not unsafe_dates and not unsafe_pools and not pool_errors:
            unsafe_dates.update(EXPECTED_ORDERS)
            pools, pool_errors = make_pools(orders,unsafe_pools,unsafe_dates)
            errors.extend(pool_errors)
    controls = make_controls(orders,pools)
    zero_errors = check_zero_controls(orders,pools,controls)
    if zero_errors:
        errors.extend(zero_errors)
        unsafe_pools.update(tuple(e['key'][:3]) for e in zero_errors)
        pools, pool_errors = make_pools(orders,unsafe_pools,unsafe_dates)
        errors.extend(pool_errors)
        controls = make_controls(orders,pools)
    if not errors:
        unique_controls = len({tuple(str(r[k]) for k in ('execution','security_id','side','model','radius','mode'))
                               for r in controls})
        if len(controls) != 670 or unique_controls != 670:
            errors.append(dict(scope='input',key='controls',reason='control count or duplicate keys'))
            unsafe_dates.update(EXPECTED_ORDERS)
            pools, pool_errors = make_pools(orders,unsafe_pools,unsafe_dates)
            errors.extend(pool_errors)
            controls = make_controls(orders,pools)
    write_csv(output_dir/'orders_audit.csv',orders)
    write_csv(output_dir/'positions_audit.csv',positions)
    write_csv(output_dir/'accounts_audit.csv',accounts)
    write_csv(output_dir/'pools.csv',pools)
    write_csv(output_dir/'controls.csv',controls,
              ['execution','security_id','side','model','radius','mode','qty','capacity','filled','walk_usd','gross_usd','fee_usd'])
    write_csv(output_dir/'summary.csv',summarize(orders,pools,controls))
    write_json(output_dir/'input_hashes.json',recovered['source_hashes'])
    write_json(output_dir/'stops.json',errors)
    if errors:
        print(f'STOP errors={len(errors)} known_pools={sum(p["status"] == "OK" for p in pools)} '
              f'controls={len(controls)}',file=sys.stderr)
        return False
    print('PASS 67 orders, 106 positions, 6 accounts, 32 pools, 670 controls')
    return True


def main():
    if len(sys.argv) != 3:
        print('usage: run.py INPUT OUTPUT',file=sys.stderr)
        return 2
    try:
        return 0 if audit(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()) else 1
    except (Stop, OSError, ValueError, KeyError) as error:
        print('STOP', type(error).__name__, str(error) if isinstance(error, Stop) else 'input or I/O error',file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
