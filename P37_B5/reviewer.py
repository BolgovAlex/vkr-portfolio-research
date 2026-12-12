"""Независимый контроль B5. Только стандартная библиотека и синтетика."""
from collections import Counter
from fractions import Fraction as F
from itertools import combinations, combinations_with_replacement, product
from random import Random

if not __debug__:
    raise RuntimeError("Нужны проверки assert")


def choose(scores, unit):
    # Порядок вставки от лучшего ключа к худшему. None означает возврат.
    eligible = [q for q in scores if scores[q] > unit]
    for q in eligible:
        if all(scores[b] <= scores[q] + unit for b in eligible):
            return q
    return None


def partition(left, right, forms):
    # Между соседними корнями постоянны порядки всех масок, допуск и полоса.
    lines = set(line for masks in forms.values() for line in masks)
    lines.add((0, 0))
    cuts = {left, right}
    for (a, b), (c, d) in combinations(lines, 2):
        if a != c:
            for delta in (-1, 0, 1):
                root = F(d - b + delta, a - c)
                if left < root < right:
                    cuts.add(root)
    knots = sorted(cuts)
    samples = knots + [(a + b) / 2 for a, b in zip(knots, knots[1:])]
    answers = set()
    for x in samples:
        scores = {q: min(a*x + b for a, b in lines) for q, lines in forms.items()}
        answers.add(choose(scores, 1))
    return answers, len(samples)


def one_dimensional(solve):
    counts, visited = Counter(), 0

    def check(forms, left=F(0), right=F(1)):
        nonlocal visited
        answers, n = partition(left, right, forms)
        visited += n
        result = solve(1, [(-1, left), (1, -right)], forms)
        assert result.constant == (len(answers) == 1), (forms, left, right, answers, result)
        counts["changes" if len(answers) > 1 else "fallback" if None in answers else "wins"] += 1
        return answers

    # q достигает полосы в единственной точке 1/3. Иначе выбирается w.
    assert check({"q": ((3, 1), (-3, 3)), "w": ((0, 3),)}) == {"q", "w"}
    # Допуск D > 1 только внутри узкого интервала.
    h = F(1, 2**80)
    assert check({"a": ((1, F(2, 3)+h), (-1, F(4, 3)+h))}) == {"a", None}
    assert check({}) == {None}
    assert check({"a": ((0, 1),), "b": ((0, 2),)}, F(3, 7), F(3, 7)) == {"b"}
    lines = ((0, 0), (0, 1), (0, 2), (0, 3), (2, 1), (-2, 3), (3, 0))
    masks = list(combinations_with_replacement(lines, 2))
    for a, b in product(masks, repeat=2):
        check({"a": a, "b": b})
    rng = Random(50137)
    for i in range(256):
        def draw():
            return F(rng.randint(-6, 9), rng.randint(1, 5))
        forms = {str(j): tuple((draw(), draw()) for _ in range(rng.randint(1, 4)))
                 for j in range(rng.randint(1, 4))}
        check(forms, *sorted((draw(), draw())))
    print("1D", dict(sorted(counts.items())), "cases", sum(counts.values()), "samples", visited)


def pieces(bounds):
    vals = sorted({x for x in bounds if 0 <= x <= 1} | {F(0), F(1)})
    return vals + [(x+y)/2 for x, y in zip(vals, vals[1:])]


def split2(domain, forms):
    # Прямые сравнений в исходных координатах. Разбиение по вертикали.
    lines = {u for masks in forms.values() for u in masks}
    edges = set(domain)
    for (a, b, c), (r, s, t) in combinations(lines | {(0, 0, 0)}, 2):
        for j in (-1, 0, 1):
            edges.add((a-r, b-s, c-t-j))
    xcut = {F(-c, a) for a, b, c in edges if not b and a}
    bands = {(F(-a, b), F(-c, b)) for a, b, c in edges if b}
    for (u, v), (s, t) in combinations(bands, 2):
        if u != s:
            xcut.add((t-v)/(u-s))
    # Между соседними сечениями порядок высот не меняется.
    sol, n = set(), 0
    for x in pieces(xcut):
        for y in pieces(u*x + v for u, v in bands):
            if all(a*x + b*y + c <= 0 for a, b, c in domain):
                n += 1
                scores = {q: min(a*x + b*y + c for a, b, c in masks)
                          for q, masks in forms.items()}
                sol.add(choose(scores, 1))
    return sol, n


def two_dimensional(solve):
    rng = Random(519)
    checked = changes = 0
    square = [(-1, 0, 0), (1, 0, -1), (0, -1, 0), (0, 1, -1)]
    for j in range(72):
        # Квадрат, треугольник, диагональ квадрата.
        domain = square + [[], [(1, 1, -1)], [(1, -1, 0), (-1, 1, 0)]][j % 3]
        forms = {a: tuple((rng.randint(-2, 2), rng.randint(-2, 2), rng.randint(0, 4))
                          for i in range(2)) for a in ('q', 'w')}
        ans, n = split2(domain, forms)
        checked += n
        changes += len(ans) > 1
        assert ans and solve(2, domain, forms).constant == (len(ans) == 1), (j, domain, forms, ans)
    print("2D cases", j+1, "samples", checked, "changes", changes)


def prepare(k):
    # Полный перебор по двоичным маскам внутри групп до сочетания групп.
    n = 2*k
    p = (10000,)*k + (11000,)*k
    ref = (1,) + (0,)*(k-1)
    ref += ref
    t = sum(a*b for a, b in zip(ref, p))
    tol = t // 50
    groups = []
    for price in p[::k]:
        group = [x for x in product((0, 1), repeat=k) if abs(price*sum(x)-price) <= tol]
        assert len(group) == k
        groups.append(group)
    book = {}
    for a, b in product(*groups):
        u = a + b
        nominal = sum(q*c for q, c in zip(u, p))
        reserve = F(10003, 10000)*sum(q*F(c*105, 10000) for q, c in zip(u, p))
        if t-tol <= nominal <= t and reserve <= 1000:
            book[u] = (nominal, reserve)
    assert len(book) == k*k and set(book.values()) == {(21000, F(22056615, 100000))}
    def distance(u):
        return sum(abs(a-b)*price for a, b, price in zip(ref, u, p))
    control = min(book, key=lambda u: (distance(u), u))
    assert control == ref

    # Удвоение матрицы Сильвестра и добавление противоположных сценариев.
    H = [(1,)]
    while len(H) < k:
        H = [x+x for x in H] + [x+tuple(-a for a in x) for x in H]
    rows = [x[:k] for x in H] + [tuple(-a for a in x[:k]) for x in H]
    assert all(sum(x[i]*x[j] for x in rows) == len(rows)*(i == j)
               for i, j in product(range(k), repeat=2))
    returns = []
    for z in rows:
        shocks = (0,) + tuple(2*s for s in z[1:]) + (z[0],) + tuple(-2*s for s in z[1:])
        returns.append([F(100*a, b) for a, b in zip(shocks, p)])
    def variance(u):
        active = [i for i in range(n) if u[i]]
        values = [sum(p[i]*z[i] for i in active)/t for z in returns]
        assert sum(values) == 0
        return sum(v*v for v in values)/len(values)
    baseline = variance(control)
    assert baseline == F(1, 44100)
    surviving = [u for u in sorted(book) if baseline-variance(u) > F(1, 10**15)]
    assert [(u.index(1), u.index(1, k)-k) for u in surviving] == [(j, j) for j in range(k-1, 0, -1)]
    return control, surviving


def cubes():
    # Литералы нумеруются от 1 со знаком. x хранится в четвертях, v в восьмых e.
    cache = {}
    points = explicit = 0

    def run(n, clauses, grid):
        nonlocal points, explicit
        k = n + len(clauses) + 3
        if k not in cache:
            cache[k] = prepare(k)
        M, packages = cache[k]
        totals = Counter()
        for x in product(grid, repeat=n):
            points += 1
            clause_v = tuple(24 - sum(x[i-1] if i > 0 else 4-x[-i-1] for i in c) for c in clauses)
            tail = clause_v + (16, 12)
            v = ((0,) + tuple(20+2*a for a in x) + tail
                 + (0,) + tuple(28-2*a for a in x) + tail)
            scores = {}
            for u in packages:
                # Строим две книги независимо, в том числе снимаем позиции M.
                pay = sum(a*b for a, b in zip(u, v))
                ref = sum(a*b for a, b in zip(M, v))
                vals = [pay-ref] + [(pay-u[i]*v[i])-(ref-M[i]*v[i]) for i in range(2*k)]
                explicit += len(vals)
                j = u.index(1)
                scores[j] = min(vals)
                assert scores[j] == min(v[j], v[j+k])
            selected = choose(scores, 8)
            truth = {j if a else -j for j, a in enumerate(x, 1)}
            sat = all(a in (0, 4) for a in x) and all(truth.intersection(c) for c in clauses)
            assert selected == (k-1 if sat else k-2), (clauses, x, selected)
            totals["q" if sat else "w"] += 1
        return totals

    bans = [tuple(i*s for i, s in enumerate(signs, 1))
            for signs in product((1, -1), repeat=3)]
    for clauses in (bans, bans[:-1]):
        total = run(3, clauses, range(5))
        assert total["q"] == 8-len(clauses)
        print("cube", len(clauses), "q", total["q"], "w", total["w"])
    subtotal = Counter()
    for size in range(9):
        for clauses in combinations(bans, size):
            ans = run(3, clauses, (0, 4))
            assert ans["q"] == 8-size
            subtotal.update(ans)
    print("all 256 subsets", dict(sorted(subtotal.items())))
    triples = Counter()
    for c in product((-2, -1, 1, 2), repeat=3):
        triples.update(run(2, (c,), (0, 2, 4)))
    print("all 64 triples", dict(sorted(triples.items())))
    print("sizes", sorted(cache), "points", points, "explicit masks", explicit)


if __name__ == "__main__":
    cubes()
    from geometry import solve
    one_dimensional(solve)
    two_dimensional(solve)
