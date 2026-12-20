#!/usr/bin/env python3
"""Точные денежные границы R18, без сетевых обращений и торгового движка"""
import argparse
import csv
import hashlib
import itertools
import io
from decimal import Decimal, Inexact, Rounded, getcontext
from pathlib import Path

getcontext().prec = 80
getcontext().traps[Inexact] = True
getcontext().traps[Rounded] = True
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
FILES = {
    'volume': ('research/hq_reviews/r17/volume_2019_2020.csv', '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0'),
    'orders': ('research/hq_reviews/r18/orders.csv', '7190e11cdfd095533342e19fd1773d8730f71b99472a0925e315fc247fae3134'),
    'shares': ('research/mop_dynamic_policy/a24_r17/output_2019_2020_bounds.csv', '8d1e0124be72e8434fb0be967f883b1be80374f77f328b5a5af18217ffb05645'),
}
ZERO = Decimal(0)


def load(name):
    path, digest = FILES[name]
    data = (ROOT / path).read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest, f'SHA mismatch: {path}'
    return list(csv.DictReader(data.decode().splitlines()))


def sign(lo, hi):
    return 'positive' if lo > 0 else 'negative' if hi < 0 else 'zero' if lo == hi == 0 else 'non_strict'


def value(entries, t):
    return sum((coef * price * max(0, quantity - t) for coef, price, quantity in entries), ZERO)


def extremes(entries):
    points = {0}
    for _, _, q in entries:
        points.update(t for t in (q-1, q, q+1) if t >= 0)
    vals = [(value(entries, t), t) for t in sorted(points)]
    return min(vals), min(((-v, t) for v, t in vals))


def scenario(entries, b, q, free, direction):
    if free:
        lo, neg_hi = extremes(entries)
        v, t = lo if direction == 'min' else (-neg_hi[0], neg_hi[1])
        return t * (10000 // b), v
    t = b * q // 10000
    return q, value(entries, t)


def tests():
    # Проверка каждого целого t, включая изломы и различные цены
    for a, b, p, q in itertools.product(range(5), range(5), ('0.01', '1.23', '8.7'), ('0.02', '2.71')):
        e = [(1, Decimal(p), a), (-1, Decimal(q), b)]
        lo, nh = extremes(e)
        brute = [value(e, t) for t in range(7)]
        assert lo[0] == min(brute) and -nh[0] == max(brute)
    # Все бюджеты при равенствах, группировке и нулевых вкладах
    gains = {'a': Decimal('1.01'), 'b': Decimal('1.01'), 'c': ZERO, 'd': Decimal('0.4')}
    for groups in [[('a',), ('b',), ('c',), ('d',)], [('a','c'), ('b','d')]]:
        weights = [sum((gains[k] for k in group), ZERO) for group in groups]
        for n in range(len(groups)+1):
            assert sum(sorted(weights, reverse=True)[:n], ZERO) == max(sum(c, ZERO) for c in itertools.combinations(weights, n))
    assert sign(Decimal(0), Decimal(1)) == 'non_strict'
    assert sign(Decimal('-0.01'), Decimal('-0.01')) == 'negative'
    assert scenario([(1, Decimal('2.5'), 3)], 1, 0, False, 'min') == (0, Decimal('7.5'))
    # При равенстве экстремумов выбираем минимальное t, одно V для двух цен
    tie = [(1, Decimal('1'), 2), (-1, Decimal('1'), 2)]
    assert scenario(tie, 10, None, True, 'min') == (0, ZERO)
    assert scenario(tie, 10, None, True, 'max') == (0, ZERO)
    different_prices = [(1, Decimal('1'), 3), (-1, Decimal('2'), 2)]
    for direction in ('min', 'max'):
        assigned_v, assigned_value = scenario(different_prices, 1, None, True, direction)
        assert assigned_value == value(different_prices, assigned_v // 10000)
        brute = [value(different_prices, t) for t in range(5)]
        assert assigned_value == (min(brute) if direction == 'min' else max(brute))
    assert scenario(different_prices, 10, 1234, False, 'min')[0] == 1234
    assert scenario(different_prices, 10, 1234, False, 'max')[0] == 1234
    # Независимый полный перебор совместного t и всех отзывов на трех ключах
    data = [([(1, Decimal('1.23'), 3), (-1, Decimal('2.71'), 2)], 10000),
            ([(1, Decimal('0.25'), 2), (-1, Decimal('0.51'), 3)], 20000),
            ([(1, Decimal('2'), 1), (-1, Decimal('2'), 1)], 0)]
    groups = [(0, 2), (1,)]
    for direction in ('min', 'max'):
        choose = min if direction == 'min' else max
        baseline = [scenario(e, 1, v, False, direction)[1] for e, v in data]
        free = [scenario(e, 1, v, True, direction)[1] for e, v in data]
        delta = [sum((abs(baseline[i] - free[i]) for i in g), ZERO) for g in groups]
        for k in range(len(groups) + 1):
            brute = []
            for selected in itertools.combinations(groups, k):
                released = {i for group in selected for i in group}
                ranges = [range(5) if i in released else (v // 10000,) for i, (_, v) in enumerate(data)]
                brute.extend(sum((value(data[i][0], t) for i, t in enumerate(ts)), ZERO) for ts in itertools.product(*ranges))
            edge = sum(baseline, ZERO) + (-1 if direction == 'min' else 1) * sum(sorted(delta, reverse=True)[:k], ZERO)
            assert edge == choose(brute)


def main():
    tests()
    volume, orders, shares = (load(n) for n in ('volume', 'orders', 'shares'))
    cols = ('series', 'security_id', 'lag', 'signal', 'execution', 'signed_order')
    v = [r for r in volume if r['year'] == '2020' and r['series'] in ('B','C','D')]
    assert len(v) == len(orders) == 465
    def ident(r): return tuple(r[c] for c in cols)
    vm = {ident(r): r for r in v}
    om = {ident(r): r for r in orders}
    assert len(vm) == len(om) == 465 and vm.keys() == om.keys(), 'order linkage ambiguous or mismatched'
    byseries = {}
    shared = {}
    for ident_, row in vm.items():
        series, security, lag, signal, execution, signed = ident_
        key = (security, lag)
        assert (series, key) not in byseries, f'duplicate {series} {key}'
        q = int(row['lag_volume']) if row['lag_volume'] else None
        assert (row['lag_status'] == 'Q_conditional') == (q is not None)
        assert q is None or q >= 0
        meta = (signal, execution, row['lag_status'], q)
        assert key not in shared or shared[key] == meta, f'inconsistent key {key}'
        shared[key] = meta
        order = om[ident_]
        prices = [Decimal(order[c]) for c in ('mark_usd', 'limit_usd')]
        assert all(p.is_finite() and p > 0 for p in prices), f'invalid prices {ident_}'
        byseries[series, key] = (int(signed), *prices)
    shareidx = {}
    for r in shares:
        if r['year'] == '2020' and r['metric'] == 'volume' and r['series_x'] in ('B','C','D') and r['series_y'] in ('B','C','D'):
            k = tuple(r[c] for c in ('series_x','series_y','support','b','regime','side'))
            assert k not in shareidx
            shareidx[k] = r['shared_sign']
    bounds, contributions, paths, singles, budgets, witnesses = [], [], [], [], [], []
    for x, y in (('B','C'),('B','D'),('C','D')):
        keysx = {k for s,k in byseries if s == x}; keysy = {k for s,k in byseries if s == y}
        for support, keys in (('full', keysx | keysy), ('common', keysx & keysy)):
            for b, side, pricecol, regime in itertools.product((1,10), ('buy','sell','both'), (1,2), ('conditional_Q','all_free')):
                case = {'series_x':x,'series_y':y,'support':support,'b':str(b),'side':side,'price':('mark_usd' if pricecol == 1 else 'limit_usd'),'regime':regime}
                case_id = f'USD{len(bounds) + 1:03d}'
                items = []
                for key in sorted(keys):
                    entries = []
                    for series, coef in ((x, 1),(y, -1)):
                        order = byseries.get((series,key))
                        if order is not None:
                            n = order[0]
                            if side == 'both' or (side == 'buy' and n > 0) or (side == 'sell' and n < 0):
                                entries.append((coef, order[pricecol], abs(n)))
                    q = shared[key][3]
                    free = regime == 'all_free' or q is None
                    mn = scenario(entries,b,q,free,'min'); mx = scenario(entries,b,q,free,'max')
                    for assign in (mn, mx):
                        assert isinstance(assign[0], int) and assign[0] >= 0
                        assert free or assign[0] == q
                        assert value(entries, b * assign[0] // 10000) == assign[1]
                    witnesses.append({'case_id':case_id,**case,'key_id':'|'.join(key),'status':shared[key][2], 'observed_Q': '' if q is None else q, 'min_V':mn[0], 'min_usd':str(mn[1]), 'max_V':mx[0], 'max_usd':str(mx[1])})
                    items.append((key, entries, q, free, mn, mx))
                lo = sum((i[4][1] for i in items), ZERO); hi = sum((i[5][1] for i in items), ZERO)
                sg = sign(lo,hi)
                share = shareidx[(x,y,support,str(b),regime,side)]
                bounds.append({**case,'keys':len(keys),'min_usd':str(lo),'max_usd':str(hi),'usd_sign':sg,'share_sign':share})
                if regime != 'conditional_Q' or sg not in ('positive','negative'): continue
                direction = 'min' if sg == 'positive' else 'max'
                e0 = lo if direction == 'min' else hi
                allkeys = []
                for key, entries, q, free, mn, mx in items:
                    basev, base = mn if direction == 'min' else mx
                    fv, fval = scenario(entries,b,q,True,direction)
                    gain = (base-fval) if direction == 'min' else (fval-base)
                    assert gain >= 0
                    kid = '|'.join(key)
                    contributions.append({**case,'key_id':kid,'status':shared[key][2],'base_mode':'free' if free else 'fixed','base_V':basev,'base_usd':str(base),'free_V':fv,'free_usd':str(fval),'gain_usd':str(gain)})
                    if not free: allkeys.append((gain,kid))
                ordered = sorted(allkeys, key=lambda a: (-a[0],a[1]))
                total = ZERO
                loss_at, opposite_at = None, None
                for k in range(len(ordered)+1):
                    if k: total += ordered[k-1][0]
                    edge = e0-total if sg == 'positive' else e0+total
                    if loss_at is None and (edge <= 0 if sg == 'positive' else edge >= 0): loss_at = k
                    if opposite_at is None and (edge < 0 if sg == 'positive' else edge > 0): opposite_at = k
                    paths.append({**case,'k':k,'edge_usd':str(edge),'loss_of_guarantee':edge <= 0 if sg == 'positive' else edge >= 0,'opposite':edge < 0 if sg == 'positive' else edge > 0,'released_key_ids':';'.join(z[1] for z in ordered[:k])})
                budgets.append({**case,'initial_edge_usd':str(e0),'fixed_keys':len(ordered),'loss_budget':loss_at if loss_at is not None else 'NEVER','opposite_budget':opposite_at if opposite_at is not None else 'NEVER'})
                for gain,kid in allkeys:
                    edge=e0-gain if sg == 'positive' else e0+gain
                    if (edge < 0 if sg == 'positive' else edge > 0):
                        singles.append({**case,'key_id':kid,'edge_usd':str(edge)})
    assert len(bounds) == 144
    assert len(witnesses) == 22320
    # Проверяем агрегацию сохраненных десятичных строк отдельно от расчета границ
    for index, row in enumerate(bounds, 1):
        case_id = f'USD{index:03d}'
        selected = [w for w in witnesses if w['case_id'] == case_id]
        assert len(selected) == row['keys']
        assert len({w['key_id'] for w in selected}) == len(selected)
        assert sum((Decimal(w['min_usd']) for w in selected), ZERO) == Decimal(row['min_usd'])
        assert sum((Decimal(w['max_usd']) for w in selected), ZERO) == Decimal(row['max_usd'])
    assert len(shareidx) == 72
    write('usd_bound_witnesses.csv', witnesses)
    write('usd_budgets.csv', budgets)
    write('usd_bounds.csv', bounds)
    write('usd_key_contributions.csv', contributions)
    write('usd_budget_paths.csv', paths)
    write('usd_single_flips.csv', singles, list(bounds[0])[:7]+['key_id','edge_usd'])
    print(f'PASS linked={len(om)} bounds={len(bounds)} strict_conditional={sum(r["regime"] == "conditional_Q" and r["usd_sign"] in ("positive","negative") for r in bounds)} contributions={len(contributions)} paths={len(paths)} single_flips={len(singles)} bound_witnesses={len(witnesses)}')


def write(name, rows, empty_fields=None):
    fields = list(rows[0]) if rows else empty_fields
    p = OUT/name
    f = io.StringIO(newline='')
    w=csv.DictWriter(f, fieldnames=fields, lineterminator='\n'); w.writeheader(); w.writerows(rows)
    data = f.getvalue().encode()
    if CHECK:
        assert p.read_bytes() == data, f'output differs: {p.name}'
    else:
        p.write_bytes(data)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--check',action='store_true'); CHECK = parser.parse_args().check
    main()
