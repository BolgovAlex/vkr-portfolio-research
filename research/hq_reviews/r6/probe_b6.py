"""B6. Малый точный контроль правой компоненты. Не масштабный алгоритм.

Порог равен 1 в единицах e. На вход подаются пары аффинных вкладов (b, a)
с величиной b+a*t. Контроль имеет нулевые вклады. Прямые проверяются во
всех разрывах решения и на открытых промежутках. Порядок строк задает ключ.
"""

from fractions import Fraction as Q
from itertools import combinations


def mask_lines(pair):
    (c, a), (d, b) = pair
    return ((c + d, a + b), (d, b), (c, a))


def pick(rows, t):
    scores = {
        name: min(Q(b) + t * a for b, a in mask_lines(pair)) for name, pair in rows
    }
    return next(
        (name for name, x in scores.items() if x > 1 and max(scores.values()) - x <= 1),
        None,
    )


def component(rows):
    lines = sorted({line for _, pair in rows for line in mask_lines(pair)} | {(1, 0)})
    breaks = {Q(0), Q(1)}
    for (b, a), (d, c) in combinations(lines, 2):
        if a == c:
            continue
        for offset in (-1, 0, 1):
            t = Q(d - b + offset) / Q(a - c)
            if 0 < t < 1:
                breaks.add(t)
    endpoints = sorted(breaks, reverse=True)
    ref = pick(rows, Q(1))
    for hi, lo in zip(endpoints, endpoints[1:]):
        if pick(rows, (lo + hi) / 2) != ref:
            return ref, hi, True
        if pick(rows, lo) != ref:
            return ref, lo, False
    return ref, Q(0), True


def flat(b, a=0):
    return ((b, a), (b, a))


def main():
    half = Q(1, 2)
    cases = [
        # Более приоритетный q касается полосы только при t=1/2.
        (
            "point_challenger",
            [("q", ((2, 1), (3, -1))), ("w", flat(Q(5, 2))), ("k", flat(Q(7, 2)))],
            ("w", half, False),
        ),
        # При удалении фонового k ответы другие.
        (
            "no_background",
            [("q", ((2, 1), (3, -1))), ("w", flat(Q(5, 2)))],
            ("q", Q(0), True),
        ),
        ("closed_left", [("w", flat(2)), ("k", flat(Q(7, 2), -1))], ("w", half, True)),
        ("return_at_one", [("q", flat(2, -1))], (None, Q(1), True)),
        ("empty_complete", [], (None, Q(0), True)),
        ("mask_only", [("w", ((2, 1), (3, -1)))], ("w", Q(0), True)),
    ]
    for name, rows, expected in cases:
        got = component(rows)
        if got != expected:
            raise AssertionError((name, got, expected))
        winner, left, closed = got
        print(name, winner or "S(return)", ("[" if closed else "(") + str(left) + ",1]")


if __name__ == "__main__":
    main()
