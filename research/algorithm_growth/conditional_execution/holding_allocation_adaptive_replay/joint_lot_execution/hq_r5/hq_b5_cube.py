"""B5. Малые точные примеры в единицах порога. Только искусственные данные.

Список строится при уже заданной S. Проверяются все пары, затем все маски.
Утверждения о сигнале, генераторе P19 или сложности из теста не следуют.
"""

from itertools import product
from fractions import Fraction as F

if not __debug__:
    raise RuntimeError("Запустите без -O")


def verify(n, clauses, grid):
    k = n + len(clauses) + 3
    w, q = k - 2, k - 1
    p = (10000,) * k + (11000,) * k
    S = tuple(int(i in (0, k)) for i in range(2 * k))
    T = 21000
    a = 2 * T // 100
    size = 1 << k.bit_length()
    signs = [
        tuple((-1) ** ((b & (i + 1)).bit_count() % 2) for b in range(size))
        for i in range(k)
    ]
    assert all(sum(x) == 0 for x in signs)
    assert all(
        sum(a * b for a, b in zip(x, y)) == size * (i == j)
        for i, x in enumerate(signs)
        for j, y in enumerate(signs)
    )
    shocks = [(0,) * size] + [tuple(2 * s for s in x) for x in signs[1:]]
    shocks += [signs[0]] + [tuple(-2 * s for s in x) for x in signs[1:]]

    def nominal(u):
        return sum(a * b for a, b in zip(u, p))

    def var(u):
        a, b = [shocks[i] for i, t in enumerate(u) if t]
        return F(sum((x + y) ** 2 for x, y in zip(a, b)), size * 210**2)

    def distance(u):
        return sum(abs(a - b) * c for a, b, c in zip(S, u, p))

    # Бюджеты допускают ровно по одной акции в каждой группе.
    for price in (10000, 11000):
        assert [j for j in range(k + 1) if abs((j - 1) * price) <= a] == [1]
    feasible = [
        tuple(int(h in (i, j + k)) for h in range(2 * k))
        for i, j in product(range(k), repeat=2)
    ]
    assert all(T - a <= nominal(u) <= T for u in feasible)
    buckets = {
        (nominal(u), F(10003, 10000) * F(105, 100) * F(nominal(u), 100))
        for u in feasible
    }
    assert len(buckets) == 1 and next(iter(buckets))[1] < 1000
    M = min(feasible, key=lambda u: (distance(u), u))
    assert M == S
    choices = sorted(u for u in feasible if var(M) - var(u) > F(1, 10**15))
    assert all(u[:k] == u[k:] for u in choices)
    assert [u.index(1) for u in choices] == list(range(k - 1, 0, -1))

    def winner(x):
        # Каждая дизъюнкция c исключает ровно свой набор из трех битов.
        losses = [sum(1 - u if bit else u for bit, u in zip(c, x)) for c in clauses]
        d = [F(5, 2) + (1 - total) / 2 for total in losses]
        v = (
            [0]
            + [F(5, 2) + a for a in x]
            + d
            + [F(2), F(3, 2)]
            + [0]
            + [F(7, 2) - a for a in x]
            + d
            + [F(2), F(3, 2)]
        )
        scores = {}
        for u in choices:
            signed = tuple((ui - mi) * vi for ui, mi, vi in zip(u, M, v))
            value = min(
                sum(signed[:i] + signed[i + 1 :]) for i in range(len(signed) + 1)
            )
            assert value == sum(signed) - max(0, *signed)
            scores[u] = value
        best = max(scores.values())
        assert best <= 3 and all(
            best - val <= 1 for u, val in scores.items() if u.index(1) == w
        )
        pick = min(u for u, d in scores.items() if d > 1 and best - d <= 1).index(1)
        sat = all(a in (0, 1) for a in x) and all(total >= 1 for total in losses)
        assert pick == (q if sat else w)
        return pick

    picks = [winner(x) for x in product(grid, repeat=n)]
    assert picks.count(q) == 2**n - len(clauses)
    print(
        "clauses",
        len(clauses),
        "points",
        len(picks),
        "w",
        picks.count(w),
        "q",
        picks.count(q),
        "feasible",
        len(feasible),
        "after_filter",
        len(choices),
        "common_control",
        M == S,
        "scenarios",
        size,
    )


n = 3
cube = list(product((0, 1), repeat=n))
for clauses in (cube, cube[:-1]):
    verify(n, clauses, [F(i, 4) for i in range(5)])
