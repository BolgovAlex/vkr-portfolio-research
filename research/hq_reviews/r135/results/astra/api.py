"""Две фиксированные глубины на общей зрелой истории внутри J16"""

from math import lcm
from functools import cache

import numpy as np
from r135 import feed

CUTS = tuple((j, cut) for j in range(len(feed.FIELDS)) for cut in (-.25, 0., .25))
STEPS = 32
RATE_DEN = 20
MIN_LEAF = 20


def bits(values):
    """Бит i кодирует участие строки i в группе"""
    return int.from_bytes(np.packbits(values, bitorder="little").tobytes(), "little")


def sample(s):
    data = s["train"]
    if len(data) < feed.WARMUP:
        raise ValueError("WARMUP")
    sizes = []
    previous = ""
    for month in data:
        if not previous < month["day"] < month["end"] < s["day"]:
            raise ValueError("MATURITY")
        previous = month["day"]
        n = len(month["y"])
        if not n or np.shape(month["X"]) != (n, len(feed.FIELDS)) or np.shape(month["y"]) != (n,):
            raise ValueError("TRAIN_SHAPE")
        sizes.append(n)
    current = np.asarray(s["features"], dtype=float)
    if not len(current) or current.shape != (len(current), len(feed.FIELDS)):
        raise ValueError("CURRENT_SHAPE")
    x = np.concatenate([m["X"] for m in data], dtype=float)
    y = np.concatenate([m["y"] for m in data], dtype=float)
    if not all(np.isfinite(v).all() for v in (x, y, current)):
        raise ValueError("NONFINITE")
    return x, y, np.repeat(sizes, sizes), current


def statistics(y, sizes):
    """Общие целые масштабы веса и метки, без округления исходных float"""
    multiple = lcm(*map(int, np.unique(sizes)))
    weights = multiple // sizes
    groups = [(bits(weights == w), int(w)) for w in np.unique(weights)]
    labels = [float(v).as_integer_ratio() for v in np.unique(y)]
    unit = max(d for _, d in labels)
    totals = [(bits(y == v) & mask, w * a * (unit // d))
              for v, (a, d) in zip(np.unique(y), labels, strict=True)
              for mask, w in groups]
    totals = [(mask, c) for mask, c in totals if mask and c]

    @cache
    def mass(mask):
        return sum((mask & g).bit_count() * w for g, w in groups)

    @cache
    def target(mask):
        return sum((mask & g).bit_count() * c for g, c in totals)

    return unit, mass, target


def split(node, cuts, mass, residual):
    """Выгрыш SSE с общим положительным делителем массы родителя"""
    best = None
    top, bottom = 0, 1
    n = node.bit_count()
    if n < 2 * MIN_LEAF:
        return None
    w, s = mass(node), residual(node)
    for k, cut in enumerate(cuts):
        left = node & cut
        if not MIN_LEAF <= left.bit_count() <= n - MIN_LEAF:
            continue
        a = mass(left)
        gain = (residual(left) * w - s * a) ** 2
        divisor = a * (w - a)
        if gain * bottom > top * divisor:
            best, top, bottom = k, gain, divisor
    return best


def fit(root, cuts, current_sets, count, stats, depth):
    """Сумма по листьям прежних шагов в единицах 1 / (unit × scale)"""
    unit, mass, target = stats
    scale = 1
    coefficients = {}
    fitted = [0] * count
    usage = dict(root_splits=0, depth_two=0, second_splits=0, mixed_trees=0)
    for _ in range(STEPS):
        # Вклад каждого прежнего листа в остаток узла зависит только от массы пересечения
        def residual(mask):
            return target(mask) * scale - sum(
                c * mass(mask & g) for g, c in coefficients.items())

        nodes = [(root, (1 << count) - 1)]
        leaves = []
        first = None
        mixed = False
        for level in range(depth):
            children = []
            for node, test in nodes:
                k = split(node, cuts, mass, residual)
                if k is None:
                    leaves.append((node, test))
                    continue
                if level == 0:
                    first = k
                    usage["root_splits"] += 1
                elif first is not None:
                    usage["second_splits"] += 1
                    mixed |= CUTS[first][0] != CUTS[k][0]
                left, selected = node & cuts[k], test & current_sets[k]
                children.extend(((left, selected), (node ^ left, test ^ selected)))
            nodes = children
        leaves.extend(nodes)
        usage["depth_two"] += int(len(leaves) >= 3)
        usage["mixed_trees"] += int(mixed)

        # Все листья оцениваются на одном остатке до прибавления дерева
        common = lcm(*(mass(g) for g, _ in leaves))
        factor = RATE_DEN * common
        steps = [(g, test, residual(g) * (common // mass(g))) for g, test in leaves]
        scale *= factor
        coefficients = {g: c * factor for g, c in coefficients.items()}
        fitted = [v * factor for v in fitted]
        for g, test, step in steps:
            coefficients[g] = coefficients.get(g, 0) + step
            for i in range(count):
                if test & (1 << i):
                    fitted[i] += step
    return np.array([v / (unit * scale) for v in fitted], dtype=float), usage


def forecast(s) -> tuple[dict, dict]:
    if not s["rank_ok"]:
        return {}, {}
    x, y, sizes, current = sample(s)
    root = (1 << len(y)) - 1
    cuts = tuple(bits(x[:, j] <= v) for j, v in CUTS)
    current_sets = tuple(bits(current[:, j] <= v) for j, v in CUTS)
    stats = statistics(y, sizes)
    scores, usage = {}, {}
    for model, depth in (("stumps", 1), ("trees", 2)):
        scores[model], usage[model] = fit(root, cuts, current_sets, len(current), stats, depth)
    return scores, dict(days=len(s["train"]), rows=len(y), **usage)


def predict(s):
    """Интерфейс общей сборки, без журналов и состояния между вызовами"""
    return forecast(s)[0]
