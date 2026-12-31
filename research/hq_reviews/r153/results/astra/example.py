"""Два равновероятных сценария и заданные веса без оптимизатора"""

from math import fsum

from r153 import feed
from r153.results.astra.api import _moments


def certificate(paths, weights):
    """Вычислить разрыв через ковариацию каждого выпуска с готовой корзиной"""
    x = tuple(feed.change(weights, r) for r in paths)
    mu = fsum(x) / len(x)
    centered = tuple(y - mu for y in x)
    gradient = []
    for col in zip(*paths, strict=True):
        avg = fsum(col) / len(col)
        gradient.append(2 * fsum((v - avg) * d for v, d in zip(col, centered, strict=True)) / len(x))
    return feed.change(weights, gradient) - feed.CAP * fsum(sorted(gradient)[:8])


def sample():
    paths = tuple((.05,) * 8 + (t,) * 2 for t in (-.02, .02))
    weights = {"V": (.1,) * 8 + (0., 0.), "E": (.08,) * 10}
    return weights, paths


def example():
    weights, paths = sample()
    result = []
    for name in ("V", "E"):
        w = weights[name]
        y = tuple(feed.change(w, r) for r in paths)
        stats = _moments(y)
        result.append(dict(basket=name, mu_bp=fsum(y) / len(y) * 1e4,
                           variance_bp2=stats["var"] * 1e8, loss_bp=stats["loss"] * 1e4,
                           level_bp=stats["level"] * 1e4, jensen_bp=stats["jensen"] * 1e4,
                           gap_bp2=certificate(paths, w) * 1e8))
    return result
