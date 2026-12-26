"""Полный независимый перебор 600 искусственных сравнений R38"""
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from random import Random
import sys

sys.path.insert(0, str(Path('research/hq_reviews/r38/results/terra_a').resolve()))
import pairwise


def make_book(rows, model, qa, nav):
    return {'model': model, 'nav_cents': nav,
            'positions': [dict(security_id=sid, Q=a if qa else b, S=s, L=l, P=p)
                          for sid, a, b, s, l, p in rows if (a if qa else b) > 0]}


def exact_loss(rows, q_index, quantities):
    return sum(10000 * row[q_index] * row[3] -
               9997 * (k * row[5] + (row[q_index] - k) * row[4])
               for row, k in zip(rows, quantities))


def vectors(rows, mode):
    if mode == 'COMMON':
        for ds in product(*(range(1 + max(a, b)) for _, a, b, *_ in rows)):
            yield tuple(min(d, row[1]) for d, row in zip(ds, rows)), tuple(min(d, row[2]) for d, row in zip(ds, rows))
    else:
        yield from product(product(*(range(1 + a) for _, a, *_ in rows)),
                           product(*(range(1 + b) for _, a, b, *_ in rows)))


def main():
    rng = Random(94593)
    count = ties = empty = straddle_no_tie = 0
    for _ in range(150):
        raw = [(rng.randint(0, 3), rng.randint(0, 3), rng.choice([100, 1000, 9989, 9997, 10000, 99995]),
                rng.randint(0, 11), rng.randint(0, 11)) for _ in range(rng.randint(1, 4))]
        rows = [(str(i), a, b, s, s - l, s - l + p) for i, (a, b, s, l, p) in enumerate(raw)]
        lim_a, lim_b = (10 * sum(row[q] * row[3] for row in rows) for q in (1, 2))
        for mode in ('COMMON', 'INDEPENDENT'):
            records = [(exact_loss(rows, 1, ka), exact_loss(rows, 2, kb)) for ka, kb in vectors(rows, mode)]
            for cap in (False, True):
                deltas = {F(lb - la, 10000) for la, lb in records if not cap or (la <= lim_a and lb <= lim_b)}
                nav_delta = (-rng.choice(sorted(deltas)) if deltas and rng.randrange(3) == 0
                             else F(rng.randint(-100, 100), rng.choice([1, 10000, 997])))
                a, b = make_book(rows, 'A', True, nav_delta), make_book(rows, 'B', False, F(0))
                got = pairwise.analyze(a, b, mode, cap)
                count += 1
                if not deltas:
                    empty += 1
                    assert got['status'] == 'NO_FEASIBLE' and got['min_delta_cents'] is None
                    continue
                expected = {x + nav_delta for x in deltas}
                lo, hi = min(expected), max(expected)
                tie = 0 in expected
                ties += tie
                straddle_no_tie += lo < 0 < hi and not tie
                assert got['status'] == 'OK' and (got['min_delta_cents'], got['max_delta_cents']) == (lo, hi)
                assert got['strict_sign_change'] == (lo < 0 < hi)
                assert got['zero_status'] == ('ATTAINABLE' if tie else 'NOT_ATTAINABLE')
                checks = [('min_witness', lo), ('max_witness', hi)] + ([('zero_witness', 0)] if tie else [])
                for key, target in checks:
                    w = got[key]
                    la, lb = (exact_loss(rows, q, [w[k].get(row[0], 0) for row in rows])
                              for q, k in ((1, 'k_a'), (2, 'k_b')))
                    assert nav_delta + F(lb - la, 10000) == target and (not cap or la <= lim_a and lb <= lim_b)
    assert (count, ties, straddle_no_tie, empty) == (600, 178, 121, 42)
    print(f'PASS: {count} synthetic comparisons, {ties} ties, {straddle_no_tie} strict sign reversals without equality, {empty} infeasible caps')


if __name__ == '__main__':
    main()
