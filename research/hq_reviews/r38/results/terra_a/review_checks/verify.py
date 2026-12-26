"""Независимый пересчет 36 сравнений, 72 векторов и 18 пороговых строк R37

Запуск из корня репозитория: python3.13 -I -B PATH/verify.py DIRECT_BIN R37_BIN
"""
import csv
import hashlib
import itertools
import subprocess
import sys
from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path

OUTPUT = Path('research/hq_reviews/r38/results/terra_a/output')
MODELS = 'HBM'
SHIFTS = {'BELOW': -1, 'AT': 0, 'ABOVE': 1}
BASE = '3e5ac754a588a6dd84d378be79d488fc7c577497'
SCALE = 1_000_000


def rows(path):
    source = Path(path)
    assert source.resolve() == Path.cwd() / source
    with open(source, newline='', encoding='utf-8') as stream:
        return list(csv.DictReader(stream))


def commands(binary, payload):
    raw = subprocess.check_output([binary], input=payload, text=True)
    return [tuple(map(int, line.split())) for line in raw.splitlines()]


def inputs():
    nav = {r['model']: int(F(r['nav_usd']) * SCALE) for r in rows('research/hq_reviews/r35/inputs/books.csv')}
    q, px = defaultdict(dict), {}
    for r in rows('research/hq_reviews/r35/inputs/limits.csv'):
        sid = r['security_id']
        prices = (int(F(r['mark_usd']) * 100), int(r['sell_limit_cents']), r['symbol'])
        assert px.setdefault(sid, prices) == prices
        assert sid not in q[r['model']]
        q[r['model']][sid] = int(r['shares'])
    assert set(nav) == set(q) == set(MODELS) and len(px) == 4
    return nav, q, px


def losses(book, shift, q, px):
    positions = [(qty, *px[sid][:2]) for sid, qty in sorted(q[book].items())]
    base = sum(qty * (10000 * mark - 9997 * limit) for qty, mark, limit in positions)
    mark = sum(qty * mark for qty, mark, _ in positions)
    weights = [9997 * (mark + shift - limit) for _, mark, limit in positions]
    midpoint = len(positions) // 2

    def gains(indices):
        domains = [range(positions[i][0] + 1) for i in indices]
        return {sum(weights[i] * k for i, k in zip(indices, vec)) for vec in itertools.product(*domains)}

    left = gains(range(midpoint))
    right = sorted(gains(range(midpoint, len(positions))))
    cutoff = base - 10 * mark
    min_accepted = min(x + right[i] for x in left if (i := bisect_left(right, cutoff - x)) < len(right))
    return base, mark, base - max(left) - max(right), base - min_accepted


def verify_comparisons(nav, q, px, direct):
    payload = '\n'.join(' '.join(map(str, (*px[sid][:2], *(q[m].get(sid, 0) for m in MODELS))))
                        for sid in sorted(px))
    payload += '\n' + ' '.join(str(nav[m]) for m in MODELS) + '\n'
    common = {(shift, MODELS[a], MODELS[b]): tuple(bounds)
              for shift, a, b, *bounds in commands(direct, payload)}
    loss = {(m, shift): losses(m, shift, q, px) for m in MODELS for shift in SHIFTS.values()}
    bounds, reversal = {}, set()
    for r in rows(OUTPUT / 'comparisons.csv'):
        pair, scenario, mode, cap_text = key = tuple(r[k] for k in ('pair', 'scenario', 'mode', 'cap'))
        a, b = pair.split('-')
        shift, cap = SHIFTS[scenario], cap_text == 'TRUE'
        base_a, mark_a, min_a, constrained_a = loss[(a, shift)]
        base_b, mark_b, min_b, constrained_b = loss[(b, shift)]
        delta = nav[a] - nav[b]
        assert F(r['initial_delta_usd_exact']) * SCALE == delta
        assert tuple(F(r[k]) * SCALE for k in ('loss_cap_a_usd_exact', 'loss_cap_b_usd_exact')) == (10 * mark_a, 10 * mark_b)
        if mode == 'COMMON':
            choices = common[(shift, a, b)]
            lo, hi = choices[2:] if cap else choices[:2]
        else:
            assert mode == 'INDEPENDENT'
            max_a, max_b = (constrained_a, constrained_b) if cap else (base_a, base_b)
            lo, hi = delta - max_a + min_b, delta - min_a + max_b
        assert tuple(F(r[k]) * SCALE for k in ('min_delta_usd_exact', 'max_delta_usd_exact')) == (lo, hi)
        assert (delta - base_a + base_b) % 9997
        assert r['zero_status'] == 'NOT_ATTAINABLE' and r['zero_proof_reason'] == 'NON_INTEGRAL_TARGET'
        flags = {'negative_possible': lo < 0, 'positive_possible': hi > 0, 'both_strict_signs_possible': lo < 0 < hi,
                 'reverse_initial_order_possible': lo < 0 if delta > 0 else hi > 0}
        assert all(r[k] == str(v).upper() for k, v in flags.items())
        if flags['both_strict_signs_possible']:
            reversal.add(key)
        assert r['status'] == 'OK' and r['authorization'] == 'NOT_GRANTED'
        assert {r[k] for k in ('execution', 'actual_depth', 'actual_price', 'slippage')} == {'UNKNOWN'}
        assert key not in bounds
        bounds[key] = (lo, hi)
    assert len(bounds) == 36 and reversal == {('H-M', s, 'INDEPENDENT', 'FALSE') for s in SHIFTS}
    return bounds, loss


def verify_r37(q, px, r37):
    payload = ''.join(' '.join(map(str, (*prices[:2], q[m].get(sid, 0)))) + '\n'
                      for m in MODELS for sid, prices in sorted(px.items()))
    by_shift = {v: k for k, v in SHIFTS.items()}
    calc = {}
    for m, shift, *vals in commands(r37, payload):
        calc[(MODELS[m], by_shift[shift], 'BOOK')] = vals[:3]
        calc[(MODELS[m], by_shift[shift], 'PERSONAL')] = vals[3:]
    expected = {}
    for r in rows('research/hq_reviews/r38/inputs/depth.csv'):
        key = tuple(r[k] for k in ('model', 'scenario', 'criterion'))
        low, fail, threshold = calc[key]
        assert tuple(F(r[k]) * 100 for k in ('minimum_usd', 'largest_failure_usd', 'guarantee_usd', 'gap_usd')) == (
            low, fail, threshold, threshold - low)
        assert r['actual_depth'] == 'UNKNOWN' and key not in expected
        expected[key] = low, threshold
    assert len(expected) == 18 and set(calc) == set(expected)
    return expected


def verify_witnesses(nav, q, px, bounds, loss, refs):
    vectors = defaultdict(list)
    for r in rows(OUTPUT / 'witnesses.csv'):
        vectors[tuple(r[k] for k in ('pair', 'scenario', 'mode', 'cap', 'witness'))].append(r)
    assert sum(map(len, vectors.values())) == 288 and len(vectors) == 72
    for (pair, scenario, mode, cap, end), items in vectors.items():
        a, b = pair.split('-')
        shift = SHIFTS[scenario]
        assert len(items) == len(set(q[a]) | set(q[b])) == len({r['security_id'] for r in items})
        totals = [0, 0]
        depth = [0, 0]
        personal = [True, True]
        for r in items:
            sid = r['security_id']
            mark, limit, symbol = px[sid]
            price = mark + shift
            quantities = (q[a].get(sid, 0), q[b].get(sid, 0))
            assert r['symbol'] == symbol
            assert tuple(int(r[k]) for k in ('signal_cents', 'limit_cents', 'first_price_cents', 'q_a', 'q_b')) == (
                mark, limit, price, *quantities)
            k_first = tuple(int(r[k]) for k in ('first_price_qty_a', 'first_price_qty_b'))
            assert all(0 <= k <= shares for k, shares in zip(k_first, quantities))
            if mode == 'COMMON':
                d = int(r['common_depth_shares'])
                assert 0 <= d <= max(quantities) and k_first == tuple(min(d, shares) for shares in quantities)
                assert not r['independent_depth_a_shares'] and not r['independent_depth_b_shares']
            else:
                assert not r['common_depth_shares']
                assert k_first == tuple(int(r[k]) for k in ('independent_depth_a_shares', 'independent_depth_b_shares'))
            by_item = []
            for j, (shares, first) in enumerate(zip(quantities, k_first)):
                li = 10000 * shares * mark - 9997 * (first * price + (shares - first) * limit)
                by_item.append(li)
                totals[j] += li
                depth[j] += first * mark
                personal[j] &= li <= 10 * shares * mark
            assert tuple(F(r[k]) * SCALE for k in ('loss_a_usd_exact', 'loss_b_usd_exact', 'delta_adjustment_usd_exact')) == (
                *by_item, by_item[1] - by_item[0])
        mark_a, mark_b = (loss[(m, shift)][1] for m in (a, b))
        delta = nav[a] - nav[b] - totals[0] + totals[1]
        assert end in ('MIN', 'MAX') and delta == bounds[(pair, scenario, mode, cap)][end == 'MAX']
        book_pass = (totals[0] <= 10 * mark_a, totals[1] <= 10 * mark_b)
        assert cap != 'TRUE' or all(book_pass)
        for r in items:
            expected = {'delta_usd_exact': delta, 'book_loss_a_usd_exact': totals[0], 'book_loss_b_usd_exact': totals[1],
                        'exit_mark_a_usd_exact': mark_a * 10000, 'exit_mark_b_usd_exact': mark_b * 10000,
                        'first_notional_a_usd_exact': depth[0] * 10000, 'first_notional_b_usd_exact': depth[1] * 10000}
            assert all(F(r[k]) * SCALE == v for k, v in expected.items())
            for j, (m, side) in enumerate(zip((a, b), ('a', 'b'))):
                for criterion, passed in (('BOOK', book_pass[j]), ('PERSONAL', personal[j])):
                    low, threshold = refs[(m, scenario, criterion)]
                    c = criterion.lower()
                    assert r[f'{c}_cap_pass_{side}'] == str(passed).upper()
                    assert F(r[f'r37_{c}_min_{side}_usd_exact']) * 100 == low
                    assert F(r[f'r37_{c}_guarantee_{side}_usd_exact']) * 100 == threshold
                    assert (not passed or depth[j] >= low) and (passed or depth[j] < threshold)


def verify_hashes():
    allowed_inputs = {
        'research/hq_reviews/r35/inputs/limits.csv',
        'research/hq_reviews/r35/inputs/books.csv',
        'research/hq_reviews/r38/inputs/depth.csv',
        'research/hq_reviews/r35/results/terra_a/frontier.py',
        'research/hq_reviews/r37/results/terra_a/notional.py',
    }
    allowed_code = {str(OUTPUT.parent / name) for name in
                    ('loader.py', 'pairwise.py', 'run.py', 'test_loader.py', 'test_pairwise.py', 'test_run.py')}
    for table, allowed in (('input_hashes.csv', allowed_inputs), ('code_hashes.csv', allowed_code)):
        items = rows(OUTPUT / table)
        assert len(items) == len(allowed) and {r['path'] for r in items} == allowed
        for r in items:
            source = Path(r['path'])
            assert source.resolve() == Path.cwd() / source
            raw = source.read_bytes()
            assert hashlib.sha256(raw).hexdigest() == r['sha256']
            if table == 'input_hashes.csv':
                original = subprocess.check_output(['git', 'show', BASE + ':' + r['path']])
                assert hashlib.sha256(original).hexdigest() == r['sha256']


if __name__ == '__main__':
    direct, r37 = sys.argv[1:]
    verify_hashes()
    nav, q, px = inputs()
    bounds, loss = verify_comparisons(nav, q, px, direct)
    refs = verify_r37(q, px, r37)
    verify_witnesses(nav, q, px, bounds, loss, refs)
    print('PASS: 36 comparisons, 72 vectors, 288 security rows, 18 R37 threshold rows, 11 hashes')
