"""Терминальная потеря, потеря от старта и просадка по месячным закрытиям"""

from fractions import Fraction as Q
from itertools import accumulate
from operator import mul
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r155 import feed as base
from r156 import feed as sizing
from r156.feed import BOOKS, LIMIT, CENTS, ORIGINS, require

YEAR = base.YEAR
HALF = base.HALF
N = base.PAIRS


def stresses(path):
    """Три максимума, для которых нарушение при доле z эквивалентно zD > 1"""
    require(path[0] == 1 and min(path) > 0, "Путь")
    peak = path[0]
    dd = 0
    for value in path[1:]:
        dd = max(dd, 1 + 3 * peak - 4 * value)
        peak = max(peak, value)
    return 4 * (1 - path[-1]), 4 * (1 - min(path)), dd


def blocks(history):
    require(len(history) == base.HISTORY and min(history) > 0, "История")
    paths = [
        tuple(accumulate(history[i : i + HALF], mul, initial=Q(1)))
        for i in range(len(history) - HALF + 1)
    ]
    scale = max(v.denominator for path in paths for v in path)
    require(all(scale % v.denominator == 0 for path in paths for v in path), "Шкала")
    return tuple(
        tuple(v.numerator * (scale // v.denominator) for v in path) for path in paths
    ), scale


def profile(path):
    peak = path[0]
    worst = -peak
    for current in path[1:]:
        worst = max(worst, 3 * peak - 4 * current)
        peak = max(peak, current)
    return path[-1], min(path), peak, worst


def matrices(paths, scale):
    """Числители D для падения от старта и от пика при знаменателе scale²"""
    den = scale * scale
    p = tuple(map(profile, paths))
    first, second = p[:N], p[HALF:]
    require(len(first) == len(second) == N, "Число блоков")
    start = []
    draw = []
    for end, low, peak, worst in first:
        h = low * scale
        l = worst * scale
        c = 3 * peak * scale
        start.append(tuple(4 * (den - min(h, end * v)) for _, v, _, _ in second))
        draw.append(
            tuple(den + max(l, end * d, c - 4 * end * v) for _, v, _, d in second)
        )
    return tuple(start), tuple(draw)


def third(matrix):
    """Наибольший минимум трех ячеек в разных строках и столбцах"""
    n = len(matrix)
    require(n >= 3 and all(len(row) == n for row in matrix), "Квадратная матрица")
    # После удаления двух вершин уцелела хотя бы одна из трех старших ячеек каждой оставшейся строки
    edges = [
        (v, i, j)
        for i, row in enumerate(matrix)
        for v, j in sorted(((value, j) for j, value in enumerate(row)), reverse=True)[
            :3
        ]
    ]
    edges.sort(reverse=True)

    def cover(depth, rows, cols):
        value, i, j = next(e for e in edges if e[1] not in rows and e[2] not in cols)
        if depth == 0:
            return value
        return min(
            cover(depth - 1, rows + (i,), cols), cover(depth - 1, rows, cols + (j,))
        )

    return cover(2, (), ())


def ceiling(numerator, den):
    return Q(den, numerator) if numerator > den else Q(1)


def smaller(row, old, new):
    require(0 < new <= old <= 1, "Вложение ограничений")
    return new < old and sizing.sign_at(row["diff"], row["den"], new) > 0


def extend(row, history):
    paths, scale = blocks(history)
    for ends, sample in ((row["x"], paths[:N]), (row["y"], paths[HALF:])):
        require(
            all(
                v * scale == path[-1] * row["unit"]
                for v, path in zip(ends, sample, strict=True)
            ),
            "Границы полугодий",
        )
    start, draw = matrices(paths, scale)
    den = scale**2
    cap_s = ceiling(third(start), den)
    cap_d = ceiling(third(draw), den)
    z_s, z_d = min(row["lo"], cap_s), min(row["lo"], cap_d)
    cut_s = smaller(row, row["cap_r"], cap_s)
    cut_d = smaller(row, row["cap_r"], cap_d)
    peak = smaller(row, cap_s, cap_d)
    require(
        cut_s == (row["z_r"] > z_s)
        and cut_d == (row["z_r"] > z_d)
        and peak == (z_s > z_d),
        "Пограничная доля",
    )
    return dict(
        **row,
        paths=paths,
        scale=scale,
        cap_s=cap_s,
        cap_d=cap_d,
        z_s=z_s,
        z_d=z_d,
        cut_s=cut_s,
        cut_d=cut_d,
        peak=peak,
    )


def _read(root, evaluate):
    months = {k: [] for k in BOOKS}
    end = base.N if evaluate else base.LAST

    def stream():
        for kind, item in base.archive.events(
            Path(root), with_close=True, through=base.archive.DAYS[end - 1]
        ):
            if kind == "close":
                for k in BOOKS:
                    months[k].append(base.dyadic(item["books"][k]["multiplier"]))
            yield kind, item

    data = base.frames(stream(), evaluate=evaluate)
    require(all(len(a) == end for a in months.values()), "Календарь")
    return data, months


def panel(root, *, evaluate=False):
    past, months = _read(root, False)
    plans = {}
    for k in BOOKS:
        plans[k] = tuple(
            extend(row, months[k][row["t"] - base.HISTORY : row["t"]])
            for row in sizing.decisions(past[k])
        )
    if not evaluate:
        return plans
    (archive, losses), full = _read(root, True)
    require(
        archive == past and all(full[k][: base.LAST] == months[k] for k in BOOKS),
        "Нарушена граница входа",
    )
    observed = {}
    for k in BOOKS:
        observed[k] = tuple(
            tuple(accumulate(full[k][t : t + YEAR], mul, initial=Q(1)))
            for t in range(base.HISTORY, base.LAST + 1)
        )
        require(
            all(
                len(p) == YEAR + 1 and 1 - p[-1] == loss
                for p, loss in zip(observed[k], losses[k], strict=True)
            ),
            "Годовой исход",
        )
    return plans, observed
