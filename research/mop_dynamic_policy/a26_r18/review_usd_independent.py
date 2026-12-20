"""Независимый пересчет денежной части A26 на точных дробях."""

from collections import Counter, defaultdict
from csv import DictReader
from datetime import date
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DIGESTS = {
    'research/hq_reviews/r17/volume_2019_2020.csv': '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0',
    'research/hq_reviews/r18/orders.csv': '7190e11cdfd095533342e19fd1773d8730f71b99472a0925e315fc247fae3134',
    'research/hq_reviews/r18/signs.csv': '7f1db38108c2c6c3c9c5fa740f0d03f5ce7b2b6bdf75b75a6881b1ac76844cb9',
    'research/mop_dynamic_policy/a24_r17/output_2019_2020_bounds.csv': '8d1e0124be72e8434fb0be967f883b1be80374f77f328b5a5af18217ffb05645',
}
CASE = ('series_x', 'series_y', 'support', 'b', 'side', 'price', 'regime')
LINK = ('series', 'security_id', 'lag', 'signal', 'execution', 'signed_order')
SERIES = ('B', 'C', 'D')
ALL_PRICES = ('mark_usd', 'limit_usd')


def rows(path):
    with path.open(newline='', encoding='utf-8') as file:
        yield from DictReader(file)


def fields(row, names):
    return tuple(row[name] for name in names)


def by_key(records, key):
    result = {}
    for row in records:
        index = key(row)
        assert index not in result, index
        result[index] = row
    return result


def load_orders():
    volume = rows(ROOT / 'research/hq_reviews/r17/volume_2019_2020.csv')
    volume = by_key((r for r in volume if r['year'] == '2020' and r['series'] in SERIES),
                    lambda r: fields(r, LINK))
    orders = by_key(rows(ROOT / 'research/hq_reviews/r18/orders.csv'), lambda r: fields(r, LINK))
    assert len(orders) == 465 and orders.keys() == volume.keys()
    book, meta = defaultdict(dict), {}
    for identity, order in orders.items():
        series, sid, lag, signal, execution, signed = identity
        day0, day1, day2 = map(date.fromisoformat, (lag, signal, execution))
        assert day0 < day1 < day2 and day2.year == 2020
        key = sid + '|' + lag
        signed = int(signed)
        prices = tuple(Fraction(order[p]) for p in ALL_PRICES)
        assert signed != 0 and min(prices) > 0 and key not in book[series]
        book[series][key] = (signed, prices)
        source = volume[identity]
        observed, status = fields(source, ('lag_volume', 'lag_status'))
        fixed = int(observed) if observed else None
        assert (fixed is not None) == (status == 'Q_conditional') and (fixed is None or fixed >= 0)
        metadata = (signal, execution, status, observed, fixed)
        assert meta.setdefault(key, metadata) == metadata
    assert {s: len(b) for s, b in book.items()} == {'B': 142, 'C': 161, 'D': 162}
    assert len(meta) == 213 and sum(x[-1] is not None for x in meta.values()) == 48
    return book, meta


def reduced(a, c, p, q, t):
    return p * (a - min(a, t)) - q * (c - min(c, t))


@lru_cache(maxsize=None)
def exhaustive(a, c, p, q):
    values = [reduced(a, c, p, q, t) for t in range(max(a, c) + 1)]
    lo, hi = min(values), max(values)
    return (lo, hi), (values.index(lo), values.index(hi))


def sign(lo, hi):
    if lo > 0:
        return 'positive'
    if hi < 0:
        return 'negative'
    if lo == hi == 0:
        return 'zero'
    if lo == 0:
        return 'nonnegative_including_zero'
    if hi == 0:
        return 'nonpositive_including_zero'
    return 'crosses_zero'


def subset_extreme(fixtures, groups, k, finder):
    ends = []
    for group_count in range(k + 1):
        for chosen in combinations(groups, group_count):
            released = {i for group in chosen for i in group}
            domains = [values if i in released else (baseline,)
                       for i, (baseline, values) in enumerate(fixtures)]
            ends.extend(sum(values) for values in product(*domains))
    return finder(ends)


def synthetic():
    for a, c, p, q in product(range(5), range(5), map(Fraction, ('0.01', '1', '3')),
                              map(Fraction, ('0.01', '1', '3'))):
        ends, first = exhaustive(a, c, p, q)
        nodes = [reduced(a, c, p, q, t) for t in {0, a, c}]
        assert ends == (min(nodes), max(nodes))
        for b in (1, 10):
            step = 10000 // b
            for edge, cap in zip(ends, first):
                assert reduced(a, c, p, q, b * (cap * step) // 10000) == edge
                if cap:
                    assert reduced(a, c, p, q, b * (cap * step - 1) // 10000) != edge
    assert exhaustive(3, 3, 2, 2) == ((0, 0), (0, 0))
    assert exhaustive(0, 3, 0, 2) == ((-6, 0), (0, 3))
    assert exhaustive(0, 0, 0, 0) == ((0, 0), (0, 0))
    different_prices = tuple(reduced(1, 2, 3, 1, t) for t in range(3))
    assert different_prices == (1, -1, 0)
    fixtures = [(different_prices[0], different_prices)] * 2 + [(0, (0,))]
    groups = ((0, 2), (1,))
    assert [subset_extreme(fixtures, groups, k, min) for k in range(3)] == [2, 0, -2]
    negated = [(-base, tuple(-value for value in options)) for base, options in fixtures]
    assert [subset_extreme(negated, groups, k, max) for k in range(3)] == [-2, 0, 2]
    print('USD synthetic=PASS cap_cases=450 zero_touch=1 opposite=2')


def audit_budgets(case, sign_name, initial, local, contributions, paths, budgets, singles):
    edge_index = int(sign_name == 'negative')
    polarity = 1 if sign_name == 'positive' else -1
    gain_by_key = {}
    for key, (status, observed, actual, assigned, free, free_assigned) in local.items():
        fixed = observed != ''
        base = actual[edge_index]
        target = free[edge_index]
        gain = polarity * (base - target)
        assert gain >= 0
        row = contributions.pop((case, key))
        assert fields(row, ('status', 'base_mode')) == (status, 'fixed' if fixed else 'free')
        assert (int(row['base_V']), Fraction(row['base_usd'])) == (assigned[edge_index], base)
        assert (int(row['free_V']), Fraction(row['free_usd'])) == (free_assigned[edge_index], target)
        assert Fraction(row['gain_usd']) == gain
        if fixed:
            gain_by_key[key] = gain
        else:
            assert gain == 0

    order = sorted(gain_by_key, key=lambda key: (-gain_by_key[key], key))
    lost, opposite = [], []
    for k in range(len(order) + 1):
        chosen = set(order[:k])
        edge = sum(values[4 if key in chosen else 2][edge_index] for key, values in local.items())
        row = paths.pop((case, k))
        assert row['released_key_ids'].split(';') == (order[:k] if k else [''])
        assert Fraction(row['edge_usd']) == edge == initial - polarity * sum(gain_by_key[key] for key in chosen)
        assert row['loss_of_guarantee'] == str(edge * polarity <= 0)
        assert row['opposite'] == str(edge * polarity < 0)
        if edge * polarity <= 0:
            lost.append(k)
        if edge * polarity < 0:
            opposite.append(k)

    budget = budgets.pop(case)
    assert Fraction(budget['initial_edge_usd']) == initial
    assert int(budget['fixed_keys']) == len(order)
    assert budget['loss_budget'] == (str(lost[0]) if lost else 'NEVER')
    assert budget['opposite_budget'] == (str(opposite[0]) if opposite else 'NEVER')
    for key, gain in gain_by_key.items():
        edge = initial - polarity * gain
        if edge * polarity < 0:
            assert Fraction(singles.pop((case, key))['edge_usd']) == edge


def audit():
    for path, digest in DIGESTS.items():
        assert sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
    book, meta = load_orders()
    case_key = lambda r: fields(r, CASE)
    bounds = by_key(rows(HERE / 'usd_bounds.csv'), case_key)
    witnesses = by_key(rows(HERE / 'usd_bound_witnesses.csv'), lambda r: (case_key(r), r['key_id']))
    contributions = by_key(rows(HERE / 'usd_key_contributions.csv'), lambda r: (case_key(r), r['key_id']))
    paths = by_key(rows(HERE / 'usd_budget_paths.csv'), lambda r: (case_key(r), int(r['k'])))
    budgets = by_key(rows(HERE / 'usd_budgets.csv'), case_key)
    singles = by_key(rows(HERE / 'usd_single_flips.csv'), lambda r: (case_key(r), r['key_id']))
    assert tuple(map(len, (bounds, witnesses, contributions, paths, budgets, singles))) == (144, 22320, 772, 200, 8, 6)

    a24 = rows(ROOT / 'research/mop_dynamic_policy/a24_r17/output_2019_2020_bounds.csv')
    share_case = tuple(name for name in CASE if name != 'price')
    shares = by_key((r for r in a24 if r['year'] == '2020' and r['metric'] == 'volume'
                     and r['series_x'] in SERIES and r['series_y'] in SERIES),
                    lambda r: fields(r, share_case))
    assert len(shares) == 72
    grid = {pair + opt for pair in combinations(SERIES, 2)
            for opt in product(('full', 'common'), ('1', '10'), ('buy', 'sell', 'both'),
                               ALL_PRICES, ('conditional_Q', 'all_free'))}
    assert bounds.keys() == grid

    counts, matched, ids = Counter(), Counter(), {}
    for case, bound in bounds.items():
        left, right, support, b, side, price, regime = case
        keys = book[left].keys() & book[right].keys() if support == 'common' else book[left].keys() | book[right].keys()
        step = 10000 // int(b)
        rank = ALL_PRICES.index(price)
        local, share_ends = {}, [Fraction(0), Fraction(0)]
        share_row = shares[fields(bound, share_case)]
        assert len(keys) == int(bound['keys']) == int(share_row['keys'])

        for key in keys:
            witness = witnesses.pop((case, key))
            assert ids.setdefault(case, witness['case_id']) == witness['case_id']
            _, _, status, observed, known = meta[key]
            assert fields(witness, ('status', 'observed_Q')) == (status, observed)
            orders = [book[series].get(key, (0, (Fraction(0),) * 2)) for series in (left, right)]
            quantities = [order[0] for order in orders]
            a, c = [abs(n) if side == 'both' or side == 'buy' and n > 0
                    or side == 'sell' and n < 0 else 0 for n in quantities]
            p, q = (order[1][rank] for order in orders)
            free, free_caps = exhaustive(a, c, p, q)
            free_assigned = tuple(step * t for t in free_caps)
            actual, assigned = free, free_assigned
            s_ends, _ = exhaustive(a, c, Fraction(1), Fraction(1))
            if regime == 'conditional_Q' and known is not None:
                t = int(b) * known // 10000
                actual = (reduced(a, c, p, q, t),) * 2
                assigned = (known, known)
                s_ends = (reduced(a, c, Fraction(1), Fraction(1), t),) * 2
                counts['fixed'] += 1
            else:
                counts['free'] += 1
            witness_volumes = tuple(map(int, fields(witness, ('min_V', 'max_V'))))
            assert assigned == witness_volumes and min(witness_volumes) >= 0
            values = tuple(reduced(a, c, p, q, int(b) * v // 10000) for v in witness_volumes)
            assert values == actual == tuple(map(Fraction, fields(witness, ('min_usd', 'max_usd'))))
            local[key] = (status, observed, actual, assigned, free, free_assigned)
            for j in (0, 1):
                share_ends[j] += s_ends[j]

        usd_ends = tuple(sum(item[2][j] for item in local.values()) for j in (0, 1))
        assert usd_ends == tuple(map(Fraction, fields(bound, ('min_usd', 'max_usd'))))
        assert tuple(share_ends) == tuple(map(Fraction, fields(share_row, ('shared_min', 'shared_max'))))
        usd_sign, shares_sign = sign(*usd_ends), sign(*share_ends)
        assert shares_sign == share_row['shared_sign'] == bound['share_sign']
        assert bound['usd_sign'] == (usd_sign if usd_sign in ('positive', 'negative', 'zero') else 'non_strict')
        matched[usd_sign, shares_sign] += 1
        if regime == 'conditional_Q' and usd_sign in ('positive', 'negative'):
            initial = usd_ends[int(usd_sign == 'negative')]
            audit_budgets(case, usd_sign, initial, local, contributions, paths, budgets, singles)

    assert len(set(ids.values())) == 144
    assert counts == {'free': 19776, 'fixed': 2544}
    assert matched == {('crosses_zero', 'crosses_zero'): 132, ('positive', 'positive'): 8,
                       ('crosses_zero', 'positive'): 4}
    assert not any((witnesses, contributions, paths, budgets, singles))
    print('USD audit=PASS links=465 bounds=144 witnesses=22320 free=19776 fixed=2544')
    print('USD withdrawals=PASS key_contributions=772 paths=200 budgets=8 single_flips=6')
    print('USD versus shares=PASS shared_strict=8 shares_only_strict=4 neither_strict=132')


if __name__ == '__main__':
    synthetic()
    audit()
