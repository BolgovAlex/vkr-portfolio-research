"""Три вида просадки и их объединение при полной матрице связей"""

from fractions import Fraction
from heapq import nlargest, nsmallest
from itertools import combinations, product

from r157 import feed


def _profile(path, scale):
    """Конец, внутриблочная оценка, пик до конца и минимум после начала"""
    feed.require(len(path) == feed.HALF + 1 and path[0] == scale
                 and all(type(v) is int and v > 0 for v in path), "Полугодовой путь")
    peak = max(scale, path[1])
    worst = 3 * scale - 4 * path[1]
    for close in path[2:]:
        worst = max(worst, 3 * peak - 4 * close)
        peak = max(peak, close)
    return path[-1], worst, max(path[:-1]), min(path[1:])


def _third(columns):
    """Три разных столбца, в каждом достаточно трех наибольших строк"""
    tops = [nlargest(3, ((v, i) for i, v in enumerate(col))) for col in columns]
    return max(min(a, b, c)
               for triple in combinations(tops, 3)
               for (a, i), (b, j), (c, k) in product(*triple)
               if i != j and i != k and j != k)


def _ceilings(paths, scale):
    feed.require(type(scale) is int and scale > 0 and len(paths) == feed.N + feed.HALF,
                 "Масштаб и число путей")
    den = scale * scale
    profiles = tuple(_profile(path, scale) for path in paths)
    left, right = profiles[:feed.N], profiles[feed.HALF:]
    first = tuple(max(0, den + scale * worst) for _, worst, _, _ in left)

    # В каждой строке одинаковый порядок столбцов внутри каждого вида
    middle = nlargest(3, range(feed.N), key=lambda j: right[j][1])
    later = nsmallest(3, range(feed.N), key=lambda j: right[j][3])
    selected = sorted(set(middle + later))
    second, cross, union = {}, {}, []
    for j in selected:
        _, worst, _, low = right[j]
        second[j] = tuple(max(0, den + end * worst) for end, _, _, _ in left)
        cross[j] = tuple(max(0, den + 3 * peak * scale - 4 * end * low)
                         for end, _, peak, _ in left)
        union.append(tuple(map(max, first, second[j], cross[j])))

    critical = (nlargest(3, first)[-1],
                _third(second[j] for j in middle),
                _third(cross[j] for j in later),
                _third(union))
    return tuple(feed.ceiling(v, den) for v in critical)


def components(rows) -> dict:
    """Счетчики по одной книге, без раскрытия потолков отдельных дат"""
    full = separate = gap = missed_full = missed_r = 0
    for row in rows:
        first, second, cross, joint = _ceilings(row["paths"], row["scale"])
        limit = min(first, second, cross)
        z = row["z_r"]
        feed.require(type(z) in (int, Fraction) and 0 <= z <= 1
                     and type(row["cap_d"]) in (int, Fraction)
                     and joint == row["cap_d"] and 0 < joint <= limit <= 1,
                     "Граница объединения")
        full += joint < 1
        separate += limit < 1
        gap += joint < limit
        missed_full += joint < 1 <= limit
        missed_r += joint < z <= limit
    return dict(full=full, separate=separate, gap=gap,
                missed_full=missed_full, missed_r=missed_r)
