"""Синтетика. Запуск из корня репозитория без -O."""

from geometry import solve, F, pick
from reduction import build
from itertools import product
from math import comb


def box(*bounds):
    rows = []
    for i, (lo, hi) in enumerate(bounds):
        unit = tuple(int(j == i) for j in range(len(bounds)))
        rows.extend([tuple(-a for a in unit) + (lo,), unit + (-hi,)])
    return rows


def cubes():
    clauses = [tuple(-i if bit else i for i, bit in enumerate(x, 1))
               for x in product((0, 1), repeat=3)]
    for cnf in [clauses, clauses[:-1]]:
        result = solve(3, box(*[(0, 1)] * 3), build(3, cnf))
        changed = [x for x, y in result.samples.items() if y != ("w", False)]
        assert changed == ([] if len(cnf) == 8 else [(1, 1, 1)])
        assert result.constant == (len(cnf) == 8)
        if changed:
            assert result.samples[changed[0]] == ("q", False)
        print(f"cube-{len(cnf)}: H={result.planes} subsets={comb(result.planes, 4)} "
              f"bases={result.bases} projections={len(result.samples)} "
              f"constant={result.constant} alternative={[tuple(map(str, x)) for x in changed]}")


def pair(a, b=None):
    """Два имени, нулевой контроль. Совпадающие маски можно не повторять."""
    if b is None:
        b = a
    return (tuple(x + y for x, y in zip(a, b)), a, b)


def boundaries():
    s, q, w = ("S", True), ("q", False), ("w", False)
    unit = box((0, 1))
    line = box((-1, 1))
    assert solve(1, unit, {}, complete=False).constant is None
    assert solve(1, unit, {"q": pair((0, 2))}, complete=None).constant is None
    tiny = F(1, 2**140)
    cases = [
        ("empty", 1, unit, {}, {s}),
        ("zero-dim", 0, [], {"q": pair((1,))}, {s}),
        ("strict", 0, [], {"q": pair((1 + tiny,))}, {q}),
        ("same-label", 1, unit, {"S": pair((tiny, 1))}, {s, ("S", False)}),
        ("point", 1, box((F(1, 3), F(1, 3))), {"q": pair((3, 0))}, {s}),
        ("segment", 2, box((0, 1), (0, 1)) + [(1, 1, -1), (-1, -1, 1)],
         {"q": pair((1, 0, 1), (0, 1, 1))}, {s, q}),
        ("isolated-S", 1, line, {"q": pair((1, 1)), "w": pair((-1, 1))}, {q, w, s}),
        ("gap", 1, unit, {"w": pair((0, 2)), "q": pair((1, 3), (-1, 4))}, {w, q}),
        ("band-only-at-zero", 1, box((-F(1, 2), F(1, 2))), {"q": pair((0, F(3, 2))), "w": pair((0, 2)),
         "a": pair((1, F(5, 2))), "b": pair((-1, F(5, 2)))}, {q, w}),
        ("wide-band-test", 1, line, {"q": pair((0, F(3, 2))), "w": pair((0, 2)),
         "a": pair((1, F(5, 2))), "b": pair((-1, F(5, 2)))},
         {q, w, ("a", False), ("b", False)}),
        ("just-outside", 1, unit, {"q": pair((0, 2)), "w": pair((tiny, 3))}, {q, w}),
    ]
    for name, r, domain, forms, expected in cases:
        result = solve(r, domain, forms)
        assert set(result.samples.values()) == expected, name
        assert result.constant == (len(expected) == 1), name
        if name in ("band-only-at-zero", "wide-band-test"):
            assert [x for x, y in result.samples.items() if y == q] == [(0,)]
        if name == "gap":
            assert result.samples[(0,)] == result.samples[(1,)] == w
        if name == "isolated-S":
            assert [x for x, y in result.samples.items() if y == s] == [(0,)]
    print(f"boundary cases={len(cases)} incomplete=2 OK")

    # Без d-e остаются края, пересечения d с e и попарные равенства d.
    forms = {"q": pair((F(1, 2), 1)), "w": pair((2, F(3, 2)))}
    levels = [(0, 1)] + [f for rows in forms.values() for f in rows]
    roots = {F(0), F(1)}
    for (a, b), (c, d) in product(levels, repeat=2):
        if a != c and 0 <= (x := F(d - b, a - c)) <= 1:
            roots.add(x)
    assert roots == {0, F(1, 2), 1} and {pick(forms, (x,)) for x in roots} == {w}
    result = solve(1, unit, forms)
    assert not result.constant and result.samples[(F(1, 3),)] == q
    print("unshifted=0,1/2,1 all w; shifted witness=1/3 q")

    # Отдельный победитель внутри отрезка, не попавшего в проекции целиком.
    domain = box((-F(1, 4), F(1, 4)), (0, 1))
    forms = {"u": pair((1, 0, 1)), "v": pair((-1, 0, 1)),
             "w": pair((0, 1, 1), (0, -1, 2))}
    result = solve(2, domain, forms)
    assert not result.constant and len(result.samples) == 12
    assert set(result.samples.values()) == {s, ("u", False), ("v", False)}
    assert [y for x, y in result.samples if x == 0] == [0, 1]
    assert pick(forms, (0, F(1, 2))) == w
    print("2D: 12 projections S,u,v; direct (0,1/2) w")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Запустите без -O")
    boundaries()
    cubes()
