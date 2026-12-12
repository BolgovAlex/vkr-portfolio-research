"""J2. Сравнение на синтетике до фильтра дисперсии, стандартная библиотека.

Из неизмененной A2 извлекаются две функции по отпечаткам Git. Финансовых
данных, прогнозов, расчета победителей и доступа к хранителю здесь нет.
"""

import ast
import sys
import hashlib
from pathlib import Path
from collections import defaultdict, Counter
from decimal import Decimal as D
from itertools import product
from random import Random
from types import SimpleNamespace as NS

if not __debug__:
    raise RuntimeError("Запустите без -O")

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]


def getfn(rel, name, sha1, env):
    b = (ROOT / rel).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest() == sha1
    code = ast.parse(b.decode("utf-8"))
    (f,) = [
        node
        for node in code.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    exec(compile(ast.Module(body=[f], type_ignores=[]), rel, "exec"), env)
    return env[name]


supports = getfn(
    "marked_budget_frontier/search.py",
    "supports",
    "ef01d2b1d715d875666d9106cc28debc2bd1a641",
    {},
)


class Stop(Exception):
    pass


p27 = NS(supports=supports, SearchLimit=Stop)
a2 = getfn(
    "joint_lot_execution/selection.py",
    "enumerate_buckets",
    "65a9a33411f665e68a6cfcc61f926742ccc7d827",
    dict(p27=p27, FEE=D(".0003"), D=D),
)
F = D("1.0003")


def task(rows, cash):
    p, c, g, s, lim = zip(*rows)
    B = [sum(x * y for x, y, z in zip(p, s, g) if z == j) for j in (0, 1)]
    T = sum(B)
    assert T > 0
    return NS(
        rows=rows, p=p, c=c, g=g, s=s, lim=lim, B=B, T=T, a=T * 2 // 100, cash=cash
    )


def joined(t, nodes=2_000_000, vectors=1_000_000, collect=True):
    H = Counter()

    def tick(name, work=True):
        if work and H["work"] >= nodes:
            raise Stop("node_limit")
        if work:
            H["work"] += 1
        H[name] += 1

    def leaves(j):
        # Сдвиг считаем по глобальному T, пробу количества до отсечения по достижимости.
        ii = [i for i in range(len(t.rows)) if t.g[i] == j]
        lb = max(0, t.B[j] - t.a)
        ub = min(t.T, t.B[j] + t.a)
        n = len(ii)
        reach = [0] * (n + 1)
        reach[n] = 1
        for d in reversed(range(n)):
            i = ii[d]
            for q in range(1 + min(t.c[i], t.T // t.p[i])):
                tick("shifts")
                reach[d] |= reach[d + 1] << (q * t.p[i])
            reach[d] &= (1 << (ub + 1)) - 1
        result = []

        def rec(d, w, subtotal):
            if d == n:
                assert lb <= subtotal <= ub
                result.append((subtotal, w))
                return
            i = ii[d]
            for q in range(1 + min(t.c[i], (ub - subtotal) // t.p[i])):
                tick("trials")
                value = subtotal + t.p[i] * q
                lo = max(0, lb - value)
                hi = ub - value
                if lo <= hi and (reach[d + 1] >> lo) & ((1 << (hi + 1 - lo)) - 1):
                    tick("children", False)
                    rec(d + 1, w + (q,), value)

        tick("roots")
        rec(0, (), 0)
        return ii, result

    i0, l0 = leaves(0)
    i1, l1 = leaves(1)
    assert H["roots"] == 2
    assert H["children"] <= len(i0) * len(l0) + len(i1) * len(l1)
    assert H["trials"] <= max(1, len(l0), len(l1)) * H["shifts"]
    # В книге лоты всегда восстановлены в исходном порядке ID.
    book = defaultdict(list)
    for (x, a), (y, b) in product(l0, l1):
        tick("pairs")
        if not t.T - t.a <= x + y <= t.T:
            continue
        if H["vectors"] >= vectors:
            raise Stop("vector_limit")
        tick("vectors", False)
        if not collect:
            continue
        q = [None] * len(t.rows)
        for i, k in zip(i0 + i1, a + b, strict=True):
            q[i] = k
        R = F * sum(k * u for k, u in zip(q, t.lim))
        if R > t.cash:
            H["cash_rejected"] += 1
            continue
        book[x + y, R].append(tuple(q))
    assert H["pairs"] == len(l0) * len(l1)
    assert H["work"] == 2 + H["shifts"] + H["trials"] + H["pairs"]
    H["light"] = 2 + H["children"] + H["pairs"]
    return book, H


def verify(t):
    direct = defaultdict(list)
    V = 0
    for q in product(*(range(1 + x) for x in t.c)):
        T = sum(k * x for k, x in zip(q, t.p))
        if not t.T - t.a <= T <= t.T:
            continue
        if any(
            abs(sum(k * x for k, x, g in zip(q, t.p, t.g) if g == j) - t.B[j]) > t.a
            for j in (0, 1)
        ):
            continue
        V += 1
        R = F * sum(k * v for k, v in zip(q, t.lim))
        if R <= t.cash:
            direct[T, R].append(q)
    buys = [NS(mark_cents=p, cap=c, group=g, limit=lim) for p, c, g, s, lim in t.rows]
    rec = dict(
        allowance_cents=t.a,
        group_budget_cents=t.B,
        visited_nodes=0,
        enumerated_vectors=0,
        cash_rejected=0,
    )
    orig = a2(buys, t.cash, t.T, NS(nodes=2_000_000, vectors=200_000), rec)
    book, H = joined(t)

    def sort(b):
        return {k: sorted(v) for k, v in b.items()}

    assert sort(orig) == sort(book) == sort(direct)
    assert rec["enumerated_vectors"] == H["vectors"] == V
    assert rec["cash_rejected"] == H["cash_rejected"]
    return H


def stop(t, k, cap, code):
    try:
        joined(t, collect=False, **{k: cap})
    except Stop as exc:
        assert str(exc) == code
    else:
        raise AssertionError("missing stop")


def main():
    r = Random(129126)
    results = Counter()
    for _ in range(750):
        rows = []
        for i in range(r.randrange(1, 8)):
            p, c = r.randrange(1, 80), r.randrange(0, 4)
            rows.append(
                (
                    p,
                    c,
                    r.randrange(2),
                    r.randrange(1 + c),
                    D(p) / 100 + D(r.randrange(5)) / 10000,
                )
            )
        if not any(row[3] for row in rows):
            rows.append((3, 1, 1, 1, D(".032")))
        t = task(rows, r.choice([D(0), D(100), D(r.randrange(200)) / 100]))
        results += verify(t)
    print("triple_compat", 750, results)
    quoted = [(100, 1, i % 2, int(i < 2), D(101 + i) / 100) for i in range(4)]
    case = task(quoted, D("2.05") * F)
    h = verify(case)
    assert (h["vectors"], h["cash_rejected"], h["light"], h["work"]) == (4, 1, 14, 24)
    print("interleaved", h)
    t = task([(1, 26, i, 25, D(".01")) for i in (0, 1)], D(0))
    h = verify(t)
    print("inclusive", h)
    assert (h["pairs"], h["vectors"], h["cash_rejected"], h["light"], h["work"]) == (
        9,
        5,
        5,
        17,
        119,
    )
    joined(t, nodes=119, vectors=5)
    stop(t, "nodes", 118, "node_limit")
    stop(t, "vectors", 4, "vector_limit")
    case = task(
        [(100, 1, i % 2, int(i < 10 or i == 11), D("1.01")) for i in range(22)], D(0)
    )
    stress = joined(case, collect=False)[1]
    assert stress["vectors"] == 462**2 == 213444 and stress["work"] < 2_000_000
    print("above_A2", stress)

    # Независимый контроль площади обхода. Только счет пар и векторов.
    def uniform(m, n):
        return task(
            [
                (100, 1, int(i >= m), int(i < 6 or m <= i < m + 6), D("1.01"))
                for i in range(m + n)
            ],
            D(0),
        )

    large = uniform(12, 12)
    high = joined(large, collect=False)[1]
    assert high["vectors"] == high["pairs"] == 924**2 == 853776
    print("above_C1", high)
    stop(uniform(12, 13), "vectors", 1000000, "vector_limit")
    # Для изолированного теста счетчика работы снимаем конкурирующее ограничение.
    stop(uniform(13, 13), "vectors", 5000000, "node_limit")
    pairs = 985 * 1768
    bound = 2 + 61 + 61 * 1768 + pairs
    assert (pairs, bound, 2000000 - bound) == (1741480, 1849391, 150609)
    assert 18182 + 546 + 769624 == 788352
    print("C1_bound", bound, "headroom", 2000000 - bound)
    print("PASS")


if __name__ == "__main__":
    main()
