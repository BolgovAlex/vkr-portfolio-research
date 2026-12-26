"""Точная геометрия суммы отрезков в двух расходах, без сетки и оптимизатора"""

from dataclasses import dataclass
from fractions import Fraction as F
from typing import NamedTuple


class Point(NamedTuple):
    x: F
    y: F
    t: F


ZERO = Point(F(0), F(0), F(0))


def mix(p, q, weight):
    return Point(*(a + weight * (b - a) for a, b in zip(p, q)))


def center(points):
    if len(points) == 1:
        return points[0]
    return Point(*(sum(col, F(0)) / len(points) for col in zip(*points)))


def clip(poly, side):
    """Пересечение с side >= 0. Отрезки и отдельные точки допустимы"""
    if not poly:
        return []
    out = []
    a, u = poly[-1], side(poly[-1])
    for b in poly:
        v = side(b)
        if (u < 0 < v) or (v < 0 < u):
            out.append(mix(a, b, F(u, u-v)))
        if v >= 0:
            out.append(b)
        a, u = b, v
    return list(dict.fromkeys(out))


@dataclass(frozen=True)
class Patch:
    a: Point
    b: Point
    mask_a: int
    mask_b: int
    bits: int

    def polygon(self):
        return list(dict.fromkeys((ZERO, self.a, self.b)))

    def coefficients(self, point):
        if self.a == self.b:
            beta = point.t
        elif self.a.x != self.b.x:
            beta = (point.x - point.t * self.a.x) / (self.b.x - self.a.x)
        else:
            beta = (point.y - point.t * self.a.y) / (self.b.y - self.a.y)
        alpha = point.t - beta
        return tuple(alpha * ((self.mask_a >> j) & 1) + beta * ((self.mask_b >> j) & 1)
                     for j in range(self.bits))


def fan(x, y):
    """Угловая сортировка включает вертикальные и совпадающие направления"""
    n = len(x)
    indices = [i for i in range(n) if x[i] or y[i]]
    indices.sort(key=lambda i: (x[i] == 0, F(y[i], x[i]) if x[i] else F(0)))
    if not indices:
        yield Patch(ZERO, ZERO, 0, 0, n)
        return
    rank_two = False
    for chain in (indices, reversed(indices)):
        a, mask = ZERO, 0
        for i in chain:
            b = Point(a.x + x[i], a.y + y[i], F(1))
            next_mask = mask | (1 << i)
            if a.x * b.y != a.y * b.x:
                rank_two = True
                yield Patch(a, b, mask, next_mask, n)
            a, mask = b, next_mask
    if not rank_two:
        end = Point(F(sum(x)), F(sum(y)), F(1))
        bits = sum(1 << i for i in indices)
        yield Patch(end, end, bits, bits, n)


def bands(poly, cells, axis):
    low = min(p[axis] for p in poly)
    high = max(p[axis] for p in poly)
    for i, cell in enumerate(cells):
        if cell.lo > high:
            break
        if cell.hi < low or (cell.strict and cell.lo == high):
            continue
        part = clip(poly, lambda p: p[axis] - cell.lo) if cell.lo > low else poly
        if cell.hi < high:
            part = clip(part, lambda p: cell.hi - p[axis])
        if part:
            yield i, part


@dataclass(frozen=True)
class Hit:
    value: F
    attained: bool
    point: Point
    toward: Point
    patch: Patch
    i: int
    j: int


def update(best, name, poly, metric, select, valid, patch, i, j):
    if not poly:
        return
    scores = [metric(p) for p in poly]
    target = select(scores)
    old = best.get(name)
    if old and (select(target, old.value) != target or (target == old.value and old.attained)):
        return
    face = center([p for p, score in zip(poly, scores) if score == target])
    attained = valid(face)
    inside = face if attained else center(poly)
    if not valid(inside):
        return
    best[name] = Hit(target, attained, face, inside, patch, i, j)


def scan(wx, wy, cells_x, cells_y, ax, ay, thresholds=True):
    """ax и ay - NAV до вычета надбавки для уже фиксированных количеств"""
    best = {}
    sign = (ax[0] > ay[0]) - (ax[0] < ay[0])
    count = 0
    for patch in fan(wx, wy):
        for i, strip in bands(patch.polygon(), cells_x, 0):
            left = cells_x[i]
            for j, poly in bands(strip, cells_y, 1):
                right = cells_y[j]

                def valid(p):
                    return ((not left.strict or p.x > left.lo)
                            and (not right.strict or p.y > right.lo))

                def delta(p):
                    return ax[i] - ay[j] - p.x + p.y

                if not valid(center(poly)):
                    continue
                count += 1
                update(best, "INF", poly, delta, min, valid, patch, i, j)
                update(best, "SUP", poly, delta, max, valid, patch, i, j)
                if not thresholds or not sign:
                    continue

                def opposite(p):
                    return -sign * delta(p)

                beyond = clip(poly, opposite)
                if beyond:
                    equal = clip(beyond, lambda p: -opposite(p))
                    update(best, "EQUAL", equal, lambda p: p.t, min, valid, patch, i, j)
                    update(best, "REVERSE", beyond, lambda p: p.t, min,
                           lambda p: valid(p) and opposite(p) > 0, patch, i, j)
    return best, count
