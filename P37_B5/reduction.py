"""Синтетическое сведение 3-SAT к выбору J1 с общей отменой.

Порядок пакетов: по ключу (-T, R, количества в порядке ID).
Порядок масок: без отмены, затем отмена каждого имени в порядке ID
(A0, A1, ..., B0, B1, ...). Баллы выражены в единицах e.
"""

from fractions import Fraction as F
from itertools import product


if not __debug__:
    raise RuntimeError("Проверки конструкции требуют запуска без -O")


def _risk_filtered_pairs(size):
    # Цены и номинал в центах, резерв в долларах.
    prices = (10_000,) * size + (11_000,) * size
    reference = (0, size)
    nominal = sum(prices[i] for i in reference)
    tolerance = 2 * nominal // 100
    group_budgets = tuple(prices[i] for i in reference)
    limits = tuple(F(105, 100) * price for price in prices)

    # Поименный потолок 1: каждый вектор группы имеет j единиц, а цена
    # внутри группы постоянна. Допустимое j=1 дает все и только перекрестные пары.
    for budget in group_budgets:
        counts = [j for j in range(size + 1) if abs(j * budget - budget) <= tolerance]
        assert counts == [1]

    def key(pair):
        paid = sum(prices[i] for i in pair)
        reserve = F(10_003, 10_000) * sum(limits[i] for i in pair) / 100
        lots = tuple(int(i in pair) for i in range(2 * size))
        return -paid, reserve, lots

    pairs = list(product(range(size), range(size, 2 * size)))
    keys = {pair: key(pair) for pair in pairs}
    assert len(keys) == size**2
    assert {value[:2] for value in keys.values()} == {(-nominal, F(4_411_323, 20_000))}
    for pair, (negative_paid, reserve, _) in keys.items():
        assert nominal - tolerance <= -negative_paid <= nominal
        assert reserve <= 1_000
        assert tuple(prices[i] for i in pair) == group_budgets

    control = min(
        pairs,
        key=lambda pair: (
            sum(prices[i] for i in set(pair).symmetric_difference(reference)),
            keys[pair][2],
        ),
    )
    assert control == reference

    # Строки Уолша: ненулевые двоичные индексы дают нулевые средние.
    scenarios = 1 << size.bit_length()
    signs = [
        tuple(1 - 2 * ((path & code).bit_count() % 2) for path in range(scenarios))
        for code in range(1, size + 1)
    ]
    assert all(sum(row) == 0 for row in signs)
    for i, row in enumerate(signs):
        for j, other in enumerate(signs):
            assert sum(a * b for a, b in zip(row, other)) == scenarios * (i == j)

    shocks = [(0,) * scenarios]
    shocks.extend(tuple(2 * s for s in row) for row in signs[1:])
    shocks.append(signs[0])
    shocks.extend(tuple(-2 * s for s in row) for row in signs[1:])
    assert all(sum(row) == 0 for row in shocks)

    nominal_usd = F(nominal, 100)
    prices_usd = tuple(F(price, 100) for price in prices)
    weights = tuple(F(price, nominal) for price in prices)
    cutoff = F(1, 10**15)

    def variance(pair, ddof):
        a, b = pair
        pa, pb = prices_usd[a], prices_usd[b]
        sa, sb = shocks[a], shocks[b]
        # Cov(shock_i / price_i, shock_j / price_j) для центрированных рядов.
        aa = F(sum(s * s for s in sa), scenarios - ddof) / pa**2
        ab = F(sum(x * y for x, y in zip(sa, sb)), scenarios - ddof) / (pa * pb)
        bb = F(sum(s * s for s in sb), scenarios - ddof) / pb**2
        return weights[a] ** 2 * aa + 2 * weights[a] * weights[b] * ab + weights[b] ** 2 * bb

    control_sample = variance(control, 1)
    control_population = variance(control, 0)
    survivors = []
    for pair in pairs:
        a, b = pair[0], pair[1] - size
        # Денежная дисперсия со знаменателем K, до деления на номинал².
        expected = 0 if a == b and a > 0 else (a > 0) * 4 + (4 if b > 0 else 1)
        population = variance(pair, 0)
        sample = variance(pair, 1)
        squared_shocks = sum((x + y) ** 2 for x, y in zip(shocks[pair[0]], shocks[pair[1]]))
        assert population == F(expected, nominal_usd**2)
        assert population == F(squared_shocks, scenarios) / nominal_usd**2
        assert sample == F(squared_shocks, scenarios - 1) / nominal_usd**2
        assert sample == population * F(scenarios, scenarios - 1)
        retain = control_sample - sample > cutoff
        assert retain == (control_population - population > cutoff)
        assert retain == (a == b and a > 0)
        if retain:
            survivors.append(pair)

    survivors.sort(key=keys.__getitem__)
    assert survivors == [(i, size + i) for i in range(size - 1, 0, -1)]
    return survivors, control


def build(n, clauses):
    """Вернуть формы по пакетам на [0,1]ⁿ, с константой в конце.

    Литерал +i означает xᵢ, а -i означает 1−xᵢ. Повторы литералов
    и дизъюнкций сохраняются. Допустим пустой список дизъюнкций.
    """
    if type(n) is not int or n < 1:
        raise ValueError("Число переменных должно быть положительным целым")
    clauses = tuple(tuple(clause) for clause in clauses)
    for clause in clauses:
        if len(clause) != 3 or any(type(i) is not int or not 1 <= abs(i) <= n for i in clause):
            raise ValueError("Дизъюнкция должна содержать три литерала из ±1, ..., ±n")

    zero = (0,) * (n + 1)
    names = ["S"]
    left, right = [zero], [zero]
    for i in range(n):
        names.append(f"v{i + 1}")
        unit = tuple(int(j == i) for j in range(n))
        left.append(unit + (F(5, 2),))
        right.append(tuple(-v for v in unit) + (F(7, 2),))
    for j, clause in enumerate(clauses, 1):
        names.append(f"c{j}")
        form = [0] * n + [3]
        for literal in clause:
            form[abs(literal) - 1] += F(-1 if literal > 0 else 1, 2)
            if literal < 0:
                form[-1] -= F(1, 2)
        left.append(tuple(form))
        right.append(tuple(form))
    for name, constant in (("w", 2), ("q", F(3, 2))):
        names.append(name)
        left.append((0,) * n + (constant,))
        right.append(left[-1])

    size = len(names)
    contributions = left + right
    candidates, control = _risk_filtered_pairs(size)
    result = {}
    for pair in candidates:
        deltas = tuple(int(i in pair) - int(i in control) for i in range(2 * size))
        assert {i for i, d in enumerate(deltas) if d == 1} == set(pair)
        assert {i for i, d in enumerate(deltas) if d == -1} == set(control)
        signed = tuple(tuple(d * v for v in form) for d, form in zip(deltas, contributions))
        total = tuple(map(sum, zip(*signed)))
        masks = (total,) + tuple(
            tuple(a - b for a, b in zip(total, omitted)) for omitted in signed
        )
        assert masks[1 + control[0]] == masks[1 + control[1]] == total
        assert masks[1 + pair[0]] == contributions[pair[1]]
        assert masks[1 + pair[1]] == contributions[pair[0]]
        result[names[pair[0]]] = masks
    return result


def _check_instance(name, n, clauses, grid):
    forms = build(n, clauses)
    names = (
        ["S"]
        + [f"v{i + 1}" for i in range(n)]
        + [f"c{j + 1}" for j in range(len(clauses))]
        + ["w", "q"]
    )
    size = len(names)
    assert list(forms) == names[:0:-1]
    assert all(len(masks) == 2 * size + 1 for masks in forms.values())
    assert all(
        len(form) == n + 1 and all(type(value) in (int, F) for value in form)
        for masks in forms.values()
        for form in masks
    )

    winners = {"w": 0, "q": 0}
    for x in product(grid, repeat=n):
        sums = [
            sum(x[literal - 1] if literal > 0 else 1 - x[-literal - 1] for literal in clause)
            for clause in clauses
        ]
        expected = [(F(5, 2) + value, F(7, 2) - value) for value in x]
        expected.extend((3 - total / 2,) * 2 for total in sums)
        expected.extend(((2, 2), (F(3, 2), F(3, 2))))
        minima = {}
        for i, (a, b) in enumerate(expected, 1):
            label = names[i]
            scores = tuple(
                sum(coefficient * value for coefficient, value in zip(form, x)) + form[-1]
                for form in forms[label]
            )
            for mask, score in enumerate(scores):
                target = (a if mask != i + 1 else 0) + (b if mask != size + i + 1 else 0)
                assert score == target
            minima[label] = min(scores)
            assert minima[label] == min(a, b)
        best = max(minima.values())
        assert minima["w"] == 2 and best - minima["w"] <= 1
        winner = next(label for label in forms if minima[label] > 1 and best - minima[label] <= 1)
        is_boolean = all(value in (0, 1) for value in x)
        satisfies = all(total >= 1 for total in sums)
        assert winner == ("q" if is_boolean and satisfies else "w")
        winners[winner] += 1
    print(
        f"{name}: n={n}, clauses={len(clauses)}, points={len(grid) ** n}, "
        f"w={winners['w']}, q={winners['q']}, pairs={size**2}, "
        f"survivors={len(forms)}, masks={2 * size + 1}, paths={1 << size.bit_length()}"
    )
    return winners


if __name__ == "__main__":
    quarter_grid = tuple(F(i, 4) for i in range(5))
    cube = [
        tuple(-i if bit else i for i, bit in enumerate(vertex, 1))
        for vertex in product((0, 1), repeat=3)
    ]
    assert _check_instance("cube-full", 3, cube, quarter_grid) == {"w": 125, "q": 0}
    assert _check_instance("cube-missing-111", 3, cube[:-1], quarter_grid) == {"w": 124, "q": 1}
    assert _check_instance("duplicates", 1, [(1, 1, 1)] * 2, quarter_grid) == {"w": 4, "q": 1}
    assert _check_instance("contradiction", 1, [(1, 1, 1), (-1, -1, -1)], quarter_grid) == {
        "w": 5, "q": 0
    }
    half_grid = (F(0), F(1, 2), F(1))
    repeated = [(4, -1, 4), (4, -1, 4), (1, -1, 2), (-2, -2, 3)]
    assert _check_instance("mixed", 4, repeated, half_grid) == {"w": 72, "q": 9}
    assert _check_instance("empty", 5, [], half_grid) == {"w": 211, "q": 32}
