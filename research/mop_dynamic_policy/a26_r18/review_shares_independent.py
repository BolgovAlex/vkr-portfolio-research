"""Независимый перебор потолков и сверка свидетелей A26 в акциях."""

import csv
import hashlib
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations, product
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
PINS = {
    'volume': ('research/hq_reviews/r17/volume_2019_2020.csv', '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0'),
    'A24': ('research/mop_dynamic_policy/a24_r17/output_2019_2020_bounds.csv', '8d1e0124be72e8434fb0be967f883b1be80374f77f328b5a5af18217ffb05645'),
    'signs': ('research/hq_reviews/r18/signs.csv', '7f1db38108c2c6c3c9c5fa740f0d03f5ce7b2b6bdf75b75a6881b1ac76844cb9'),
    'orders': ('research/hq_reviews/r18/orders.csv', '7190e11cdfd095533342e19fd1773d8730f71b99472a0925e315fc247fae3134'),
}
TABLES = {
    'signs': (12, ('id',)),
    'witness': (1415, ('id', 'cusip', 'lag')),
    'thresholds': (36, ('id', 'grouping')),
    'budgets': (621, ('id', 'grouping', 'budget')),
    'groups': (585, ('id', 'grouping', 'rank')),
    'singles': (344, ('id', 'group')),
}


def rows(path):
    with path.open(newline='', encoding='utf-8') as stream:
        return list(csv.DictReader(stream))


def load_inputs():
    for path, digest in PINS.values():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
    volume = [r for r in rows(ROOT / PINS['volume'][0]) if r['year'] == '2020']
    signs = rows(ROOT / PINS['signs'][0])
    a24 = [r for r in rows(ROOT / PINS['A24'][0])
           if (r['year'] == '2020' and r['series_y'] and r['regime'] == 'conditional_Q'
               and r['metric'] == 'volume' and r['shared_sign'] in ('positive', 'negative'))]
    assert len(signs) == 12 and signs == a24
    quantities, metadata, calendar = defaultdict(dict), {}, defaultdict(set)
    for row in volume:
        key = row['security_id'], row['lag']
        series = row['series']
        signed = int(row['signed_order'])
        assert series in ('A', 'B', 'C', 'D') and series not in quantities[key] and signed
        quantities[key][series] = signed
        values = tuple(row[k] for k in ('signal', 'execution', 'lag_status', 'lag_volume'))
        assert metadata.setdefault(key, values) == values
        lag, signal, execution = map(date.fromisoformat, (key[1], *values[:2]))
        assert lag < signal < execution and execution.year == 2020
        calendar[signal].add((lag, execution))
        assert bool(values[3]) == (values[2] == 'Q_conditional')
        assert not values[3] or int(values[3]) >= 0
    assert len(volume) == 597 and len(quantities) == 214 and len(calendar) == 12
    assert all(len(days) == 1 for days in calendar.values())
    assert sum(bool(v[3]) for v in metadata.values()) == 49
    return quantities, metadata, signs


def load_outputs():
    outputs = {}
    for name, (count, columns) in TABLES.items():
        data = rows(OUT / ('shares_' + name + '.csv'))
        outputs[name] = {tuple(r[k] for k in columns): r for r in data}
        assert len(data) == len(outputs[name]) == count
    return outputs


def matches(row, fields, values):
    assert tuple(row[f] for f in fields.split()) == tuple(map(str, values)), row


def magnitude(qty, side):
    if side == 'buy':
        return max(0, qty)
    if side == 'sell':
        return max(0, -qty)
    assert side == 'both'
    return abs(qty)


def difference(a, c, t):
    return a - c - min(a, t) + min(c, t)


def audit():
    orders, metadata, signs = load_inputs()
    outputs = load_outputs()

    def take(name, *values):
        return outputs[name].pop(tuple(map(str, values)))

    day = '2020-03-30'
    expected_day = {}
    opposites = 0
    for i, row in enumerate(signs, 1):
        label = f'S{i:02}'
        x, y = row['series_x'], row['series_y']
        side, support = row['side'], row['support']
        bps = int(row['b'])
        sign = {'positive': 1, 'negative': -1}[row['shared_sign']]
        assert bps in (1, 10) and support in ('full', 'common')
        lower = upper = 0
        witnesses = {}
        for key, series in orders.items():
            present = (x in series, y in series)
            if not (all(present) if support == 'common' else any(present)):
                continue
            qx, qy = series.get(x, 0), series.get(y, 0)
            a, c = magnitude(qx, side), magnitude(qy, side)
            values = [difference(a, c, t) for t in range(max(a, c) + 1)]
            lo, hi = min(values), max(values)
            free = lo if sign == 1 else hi
            fv = 10000 * values.index(free) // bps
            signal, execution, status, observed = metadata[key]
            bv = int(observed) if observed else fv
            base = difference(a, c, bps * bv // 10000)
            gain = sign * (base - free)
            assert gain >= 0
            lower += base if observed else lo
            upper += base if observed else hi
            ids = ('|'.join(key), *key)
            actual = take('witness', label, *key)
            matches(actual, 'signal execution status observed_Q qx qy base_kind base_V base_contribution free_V free_contribution improvement key_group cusip_group lag_group',
                    (signal, execution, status, observed, qx, qy, 'fixed' if observed else 'free', bv, base, fv, free, gain, *ids))
            witnesses[key] = (observed, base, free, gain, ids, actual)
        n = len(witnesses)
        assert (n, lower, upper) == tuple(int(row[f]) for f in ('keys', 'shared_min', 'shared_max'))
        matches(take('signs', label), 'series_x series_y support b side sign keys lower upper',
                (x, y, support, bps, side, row['shared_sign'], n, lower, upper))
        base_edge = lower if sign == 1 else upper
        assert base_edge * sign > 0
        for j, grouping in enumerate(('key', 'cusip', 'lag')):
            gains = Counter()
            for observed, _, _, gain, ids, _ in witnesses.values():
                if observed:
                    gains[ids[j]] += gain
            ranked = sorted(gains, key=lambda g: (-gains[g], g))
            loss, opposite = 'NEVER', 'NEVER'
            for k in range(len(ranked) + 1):
                budget_row = take('budgets', label, grouping, k)
                stored = budget_row['selected_groups']
                chosen = set(stored.split(';')) if stored else set()
                assert stored == ';'.join(ranked[:k]) and len(chosen) == k
                edge = sum(free if ids[j] in chosen else base
                           for _, base, free, _, ids, _ in witnesses.values())
                assert edge == int(budget_row['edge'])
                assert edge == base_edge - sign * sum(sorted(gains.values(), reverse=True)[:k])
                if loss == 'NEVER' and sign * edge <= 0:
                    loss = k
                if opposite == 'NEVER' and sign * edge < 0:
                    opposite = k
            matches(take('thresholds', label, grouping), 'groups base loss opposite',
                    (len(gains), base_edge, loss, opposite))
            for rank, group in enumerate(ranked, 1):
                matches(take('groups', label, grouping, rank), 'group improvement', (group, gains[group]))
                if grouping != 'key':
                    continue
                edge = base_edge - sign * gains[group]
                loss_1, opposite_1 = int(sign * edge <= 0), int(sign * edge < 0)
                opposites += opposite_1
                matches(take('singles', label, group), 'improvement edge loss opposite',
                        (gains[group], edge, loss_1, opposite_1))
        if (x, y, side, support, bps) == ('A', 'B', 'buy', 'full', 1):
            assert base_edge == -107
            for key, (obs, base, free, gain, _, witness) in witnesses.items():
                if obs and key[1] == day:
                    edge = base_edge - sign * gain
                    expected_day[key] = (label, obs, witness['qx'], witness['qy'], witness['base_V'],
                                         base, witness['free_V'], free, gain, base_edge, edge,
                                         int(sign * edge <= 0), int(sign * edge < 0))
    assert all(not remaining for remaining in outputs.values()) and opposites == 15
    inspected = rows(OUT / 'shares_date_2020_03_30.csv')
    assert len(inspected) == len(expected_day) == 5
    assert {(r['cusip'], r['lag']) for r in inspected} == set(expected_day)
    for r in inspected:
        matches(r, 'id observed_Q qx qy base_V base_contribution free_V free_contribution improvement base_edge withdrawn_edge loss opposite',
                expected_day[r['cusip'], r['lag']])
    switched_edges = sorted(int(r['withdrawn_edge']) for r in inspected if r['opposite'] == '1')
    assert switched_edges == [2, 13]
    identity, = rows(OUT / 'shares_expd_unknown.csv')
    matches(identity, 'ticker lag cusip mapping', ('EXPD', day, '', 'UNKNOWN'))
    print('shares=PASS pins=4 orders=597 keys=214 known=49 signs=12 witnesses=1415')
    print('withdrawal=PASS thresholds=36 budgets=621 groups=585 singles=344 opposite=15')
    print('special_date=PASS known=5 opposite=2 edges=2,13 EXPD=UNKNOWN')


def synthetic():
    # Две заявки делят один потолок, включая пропущенную заявку и противоположные стороны
    for qx, qy, side, bps in product(range(-3, 4), range(-3, 4), ('buy', 'sell', 'both'), (1, 10)):
        a, c = magnitude(qx, side), magnitude(qy, side)
        step = 10000 // bps
        capacities = range(max(a, c) + 2)
        values = [difference(a, c, bps * (step * t + delta) // 10000)
                  for t, delta in product(capacities, (0, 1, step - 1))]
        assert len(values) and (min(values), max(values)) == tuple(sorted((0, a - c)))
    # Равные вклады, многоключевая группа, наблюдаемый ноль и свободный пропуск
    cases = (
        ((2, 0, 0, 'g1'), (1, 0, 0, 'g1'), (3, 1, 0, 'g2'), (1, 1, 0, 'g3'), (0, 1, None, None)),
        ((0, 2, 0, 'g1'), (0, 1, 0, 'g1'), (1, 3, 0, 'g2'), (0, 0, 0, 'g3'), (1, 0, None, None)),
        ((1, 0, 0, 'g1'), (1, 0, 0, 'g2')),
    )
    for case, sign in product(cases, (-1, 1)):
        gains = Counter()
        base = 0
        for a, c, fixed, group in case:
            vals = [sign * difference(a, c, t) for t in range(5)]
            free = min(vals)
            if fixed is None:
                base += free
            else:
                base += vals[fixed]
                gains[group] += vals[fixed] - free
        for k in range(len(gains) + 1):
            direct = []
            for m in range(k + 1):
                for subset in combinations(gains, m):
                    choices = [range(5) if fixed is None or group in subset else [fixed]
                               for _, _, fixed, group in case]
                    direct.extend(sign * sum(difference(a, c, t) for (a, c, _, _), t in zip(case, ts))
                                  for ts in product(*choices))
            assert min(direct) == base - sum(sorted(gains.values(), reverse=True)[:k])
    # Два ключа дают исходные +1 и +1. Каждый отзыв допускает -1 вместо +1
    signed_values = [(1, -1), (1, -1)]
    direct_bounds = [min(sum(values) for values in product(*signed_values)
                         if sum(value == -1 for value in values) <= k) for k in range(3)]
    assert direct_bounds == [2, 0, -2]
    assert next(k for k, v in enumerate(direct_bounds) if v <= 0) == 1
    assert next(k for k, v in enumerate(direct_bounds) if v < 0) == 2
    print('synthetic=PASS common_volume subset_enum ties grouped_keys fixed_zero missing touch')


if __name__ == '__main__':
    synthetic()
    audit()
