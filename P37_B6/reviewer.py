"""Независимый малый эталон B6. Только рациональные синтетические входы.

python -B P37_B6/reviewer.py --oracle-only    # без импорта кандидата
python -B P37_B6/reviewer.py                  # тот же набор и сверка solve
"""
import sys
from collections import Counter
from fractions import Fraction as Q
from itertools import combinations, product
from math import lcm
from random import Random


SEED = 617023
FALLBACK = ("S", True)
ZERO, ONE = Q(0), Q(1)


def explicit(rows):
    """Перейти к общей целой шкале и отдельно сложить каждую маску."""
    unit = lcm(*(x.denominator for _, terms in rows for pair in terms for x in pair))
    masks = {}
    for name, terms in rows:
        integer = [(int(unit * b), int(unit * a)) for b, a in terms]
        masks[name] = [
            (sum(b for i, (b, a) in enumerate(integer) if i != removed),
             sum(a for i, (b, a) in enumerate(integer) if i != removed))
            for removed in range(-1, len(terms))
        ]
    return masks, unit


def crossings(masks, unit):
    """Все уравнения раздела 3 B3, в том числе для неактивных масок."""
    points = {ZERO, ONE}

    def root(delta, slope):
        if slope and 0 < (t := Q(delta, slope)) < 1:
            points.add(t)

    for lines in masks.values():
        for b, a in lines:
            root(unit - b, a)
        for (b, a), (d, c) in combinations(lines, 2):
            root(d - b, a - c)
    for left, right in combinations(masks.values(), 2):
        for (b, a), (d, c) in product(left, right):
            for shift in (-unit, 0, unit):
                root(d - b + shift, a - c)
    return sorted(points)


def direct(masks, unit, t, ref=None):
    """Строгий допуск, точный максимум допущенных, включенная полоса, ключ."""
    e = unit * t.denominator
    scores = {
        name: min(b * t.denominator + a * t.numerator for b, a in lines)
        for name, lines in masks.items()
    }
    admitted = [name for name in scores if scores[name] > e]
    answer = FALLBACK
    if admitted:
        top = max(scores[name] for name in admitted)
        answer = next((name, False) for name in admitted if scores[name] >= top - e)

    # Дополнительная проверка трех событий. Эталон выбора от них не зависит.
    if ref is not None:
        w, returned = ref
        g = max(scores.values(), default=e)
        if returned:
            changed = g > e
        else:
            better = list(scores.values())[:list(scores).index(w)]
            changed = (scores[w] <= e or g > scores[w] + e
                       or (bool(better) and max(better) > e and g <= max(better) + e))
        assert changed == (answer != ref), (t, scores, ref, answer)
    return answer


def partition(rows, count):
    masks, unit = explicit(rows)
    points = crossings(masks, unit)
    ref = direct(masks, unit, ONE)
    # Последнее нарушение в порядке возрастания t определяет компоненту у 1.
    left, closed = ZERO, True
    probes = []
    for i, hi in enumerate(points):
        if i:
            lo = points[i - 1]
            t1, t2 = (2 * lo + hi) / 3, (lo + 2 * hi) / 3
            a = direct(masks, unit, t1, ref)
            b = direct(masks, unit, t2, ref)
            assert a == b, (lo, hi, a, b)
            count["open"] += 1
            probes.extend(((t1, a), (t2, b)))
            if a != ref:
                left, closed = hi, True
        here = direct(masks, unit, hi, ref)
        count["points"] += 1
        probes.append((hi, here))
        if here != ref:
            left, closed = hi, False
    return (ref, left, closed), probes


def b3(plus):
    """Вычислить E[IX]/E[X] * E[Y-cX] и E[I(Y-cX)] по четырем путям."""
    x = (104, 106) if plus else (106, 104)
    terminal = [(80, 98), (102, 96), (96, 106)]  # Z, A, B
    cost = Q(10003, 10000)
    eps = Q(1, 10**9)
    # У C и D на каждом пути Y=cX, оба лота совпадают с контролем.
    hj = [(ZERO, ZERO)] * 2
    for p in terminal:
        paths = [(x[s], p[s] * Q(x[h], 100) - cost * x[s])
                 for s, h in product(range(2), repeat=2)]
        filled = [(price, net) for price, net in paths if price <= 105]
        ratio = Q(sum(price for price, _ in filled), sum(price for price, _ in paths))
        h = ratio * sum(net for _, net in paths) / 4
        j = sum(net for _, net in filled) / 4
        hj.append((h, j))
    assert [h * 10000 for h, j in hj] == [0, 0, -57356, -5356, 5044]
    assert [j * 10000 for h, j in hj] == (
        [0, 0, -100156, 15344, -16156] if plus else [0, 0, -5656, -16156, 36344]
    )
    rows = []
    for order in ("CDB", "CDA"):
        delta = [int(i in order) - int(i in "CDZ") for i in "CDZAB"]
        rows.append((order, tuple((d * h / eps, d * (j - h) / eps)
                                  for d, (h, j) in zip(delta, hj, strict=True))))
    return rows


def check_b3(label, rows, probes):
    l, u, z = Q(504399999, 2120000000), Q(535600001, 2070000000), Q(6539, 10375)
    masks, _ = explicit(rows)
    if label == "B3+":
        assert {l, u} <= {t for t, _ in probes}
    else:
        assert z in {t for t, _ in probes}
    for t, choice in probes:
        if label == "B3+":
            expected = ("CDB", False) if t < l else FALLBACK if t <= u else ("CDA", False)
        else:
            expected = ("CDB", False)
            values = [b + a * t for b, a in masks["CDB"]]
            worst = {i for i, x in enumerate(values) if x == min(values)}
            assert worst == ({3} if t < z else {5} if t > z else {3, 5})
        assert choice == expected, (label, t, choice, expected)


def fixed():
    half = Q(1, 2)

    def flat(x, slope=0):
        return ((x, slope),) * 2

    q = ("q", ((2, 1), (3, -1)))
    w = ("w", flat(Q(5, 2)))
    k = ("k", flat(Q(7, 2)))
    yield "point_challenger", [q, w, k], (("w", False), half, False)
    yield "no_background", [q, w], (("q", False), ZERO, True)
    yield "closed_left", [("w", flat(2)), ("k", flat(Q(7, 2), -1))], (("w", False), half, True)
    yield "return_at_one", [("q", flat(2, -1))], (FALLBACK, ONE, True)
    yield "empty_complete", [], (FALLBACK, ZERO, True)
    yield "mask_only", [("w", q[1])], (("w", False), ZERO, True)
    yield "B3+", b3(True), (("CDA", False), Q(535600001, 2070000000), False)
    yield "B3-", b3(False), (("CDB", False), ZERO, True)
    yield "zero_names", [("A", ()), ("S", ())], (FALLBACK, ZERO, True)
    yield "one_name", [("C", ((3, 2),))], (FALLBACK, ZERO, True)
    yield "flag_only", [("S", flat(1, 1))], (("S", False), ZERO, False)
    yield "tie_at_one", [("z", flat(1, 1)), ("a", flat(3))], (("z", False), ONE, True)
    yield "fixed_tie", [("z", flat(2)), ("a", flat(3)), ("0", flat(3))], (("z", False), ZERO, True)
    yield "isolated_return", [("B", flat(half, 1)), ("A", flat(1 + half, -1))], (("B", False), half, False)
    yield "two_isolated", [
        ("x", ((2, 3), (4, -3))), ("y", ((1, 3), (5, -3))),
        ("w", flat(3)), ("k", flat(4))
    ], (("w", False), Q(2, 3), False)
    # Две границы различаются менее чем на 2^-200.
    tiny = Q(1, 2**211 + 3)
    yield "narrow", [("C", ((half, 1), (1 + half + tiny, -1)))], (FALLBACK, half + tiny, True)
    yield "tiny_endpoint", [("w", flat(tiny, 1))], (("w", False), ONE - tiny, False)
    yield "mask_id", [("x", ((2, 0), (2, 1)))], (("x", False), ZERO, True)
    yield "mask_tie", [("x", ((2, 1), (2, 0)))], (("x", False), ZERO, True)
    yield "mask_id_end", [("x", ((2, 1), (3, 0)))], (("x", False), ZERO, True)
    yield "mask_tie_end", [("x", ((3, 0), (2, 1)))], (("x", False), ZERO, True)
    yield "negative", [("x", ((-20, -1), (-2, -4))), ("y", flat(1))], (FALLBACK, ZERO, True)


def suite():
    yield from fixed()
    # Сетка B3. Два пакета, общий снятый лот, все варианты конечных вкладов.
    for i, endpoints in enumerate(product((-3, 0, 1, 3), repeat=6)):
        z, a, b = [(h, j - h) for h, j in zip(endpoints[::2], endpoints[1::2])]
        yield f"grid{i}", [("B", (z, (0, 0), b)), ("A", (z, a, (0, 0)))], None
    rng = Random(SEED)
    for i in range(220):
        n = rng.randint(1, 6)
        p = rng.randint(2, 6)
        def term():
            return Q(rng.randint(-6, 12), rng.randint(1, 5)), Q(rng.randint(-9, 9), rng.randint(1, 5))
        rows = [(str(n - j), tuple(term() for _ in range(p))) for j in range(n)]
        yield f"frac{i}", rows, None


def diagnostics(rows, ref, probes):
    """Проверить последний разрыв и форму D для пакета, выбранного при t=1."""
    bad = [i for i, (_, choice) in enumerate(probes) if choice != ref]
    isolated = bool(bad) and (bad[-1] == 0 or probes[bad[-1] - 1][1] == ref)
    if ref[1]:
        return isolated, "n/a"
    masks, _ = explicit(rows)
    lines = masks[ref[0]]
    left = [b for b, a in lines]
    right = [b + a for b, a in lines]
    # Для вогнутого D любое отклонение от хорды дает строгий зазор и в середине.
    if min(2 * b + a for b, a in lines) != min(left) + min(right):
        return isolated, "switch"
    ids = [[i for i, x in enumerate(v) if x == min(v)] for v in (left, right)]
    if ids[0][0] != ids[1][0]:
        return isolated, "endpoint-switch"
    return isolated, "fixed" if ids[0] == ids[1] else "endpoint-tie"


def check_reason(answer, rows, count):
    """Пересчитать в свидетеле именно ту причину, которую сообщил решатель."""
    name, returned = answer.winner
    t = answer.witness
    reason = answer.reason
    if t is None:
        assert reason == "constant"
    else:
        masks, unit = explicit(rows)
        scores = {k: min(b + a * t for b, a in lines) for k, lines in masks.items()}
        g = max(scores.values())
        if returned:
            assert reason == "admitted" and g > unit
        elif reason == "threshold":
            assert scores[name] <= unit
        elif reason == "gap":
            assert g > scores[name] + unit
        else:
            better = list(scores.values())[:list(scores).index(name)]
            assert reason == "priority" and better and max(better) > unit and g <= max(better) + unit
    count["reason_" + reason] += 1


def compare(solve, candidate_direct, rows, expected, probes, count, details, label, all_probes):
    answer = solve(rows.copy(), complete=True, fallback="S")
    assert type(answer.closed) is bool and type(answer.left) is Q, answer
    assert type(answer.winner[1]) is bool, answer
    assert (answer.winner, answer.left, answer.closed) == expected, (answer, expected)
    assert answer.isolated is details[0] and answer.mask == details[1], (answer, details)
    if answer.closed and answer.left == ZERO:
        assert answer.witness is answer.other is None, answer
    else:
        t = answer.witness
        assert type(t) in (int, Q) and ZERO <= t <= answer.left, answer
        assert not answer.closed or t < answer.left, answer
        assert direct(*explicit(rows), t) == answer.other != answer.winner, answer
        assert type(answer.other[1]) is bool, answer
        count["witnesses"] += 1
    check_reason(answer, rows, count)
    for t, choice in probes:
        assert candidate_direct(rows, t)[0] == choice, (t, choice)
        count["direct"] += 1
    if all_probes:
        # Перенос [0,t] к [0,1] позволяет проверить выбор решателя в любой точке.
        fallback = 'CDZ' if label.startswith('B3') else 'S'
        for t, choice in probes:
            prefix = [(name, tuple((b, t * a) for b, a in terms)) for name, terms in rows]
            projected = solve(prefix, complete=True, fallback=fallback)
            assert projected.winner == ((fallback, True) if choice[1] else choice), (t, choice)
            count["prefix"] += 1
        for flag in (False, None):
            assert solve(rows.copy(), complete=flag, fallback=fallback) is None
            count["unknown"] += 1


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    if sys.argv[1:] == ["--oracle-only"]:
        solve = None
    elif not sys.argv[1:]:
        from component import direct as candidate_direct, solve
    else:
        raise SystemExit("usage: reviewer.py [--oracle-only]")
    count = Counter()
    for label, rows, fixed_result in suite():
        try:
            expected, probes = partition(rows, count)
            details = diagnostics(rows, expected[0], probes)
            count["isolated"] += int(details[0])
            count["mask_" + details[1]] += 1
            if fixed_result is not None:
                assert fixed_result == expected, (fixed_result, expected)
                if label.startswith("B3"):
                    check_b3(label, rows, probes)
                print(label, expected, *details)
            _, left, closed = expected
            kind = ("full" if left == 0 and closed else "singleton" if left == 1
                    else "closed" if closed else "open_left")
            count[kind] += 1
            if solve:
                compare(solve, candidate_direct, rows, expected, probes, count,
                        details, label, fixed_result is not None)
            count["cases"] += 1
        except Exception:
            print("FAILED", label, rows)
            raise
    print("seed", SEED, "interior_samples", 2 * count["open"])
    print(dict(sorted(count.items())))
    print("PASS", "candidate" if solve else "oracle-only")


if __name__ == "__main__":
    main()

