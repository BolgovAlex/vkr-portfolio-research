"""Точная геометрия денежных оценок на единичном квадрате."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations


F = Fraction
ZERO, ONE = F(0), F(1)
CORNERS = ((ZERO, ZERO), (ZERO, ONE), (ONE, ZERO), (ONE, ONE))
SIGNS = ("-", "0", "+")


@dataclass(frozen=True, slots=True)
class Affine:
    base: Fraction
    sales: Fraction
    rights: Fraction

    def __call__(self, sales, rights):
        return self.base + self.sales * sales + self.rights * rights

    def minus(self, other):
        return Affine(self.base - other.base, self.sales - other.sales, self.rights - other.rights)

    def negate(self):
        return Affine(-self.base, -self.sales, -self.rights)


SQUARE = (Affine(ZERO, ONE, ZERO), Affine(ONE, -ONE, ZERO),
          Affine(ZERO, ZERO, ONE), Affine(ONE, ZERO, -ONE))


def sign(value):
    return "-" if value < 0 else "+" if value > 0 else "0"


def sign_set(low, high):
    tested = (low < 0, low <= 0 <= high, high > 0)
    return ",".join(s for s, admissible in zip(SIGNS, tested, strict=True) if admissible)


def corners(function):
    low = min(CORNERS, key=lambda p: function(*p))
    high = max(CORNERS, key=lambda p: function(*p))
    return function(*low), function(*high), low, high


def vertices(inequalities):
    """Вершины пересечения замкнутых полуплоскостей с квадратом."""
    lines = (*SQUARE, *inequalities)
    found = set()
    for a, b in combinations(lines, 2):
        det = a.sales * b.rights - a.rights * b.sales
        if not det:
            continue
        s = F(a.rights * b.base - a.base * b.rights, det)
        r = F(a.base * b.sales - a.sales * b.base, det)
        if all(line(s, r) >= 0 for line in lines):
            found.add((s, r))
    return tuple(sorted(found))


def dimension(points):
    if not points:
        return None
    if len(points) == 1:
        return 0
    x, y = points[0]
    dx, dy = points[1][0] - x, points[1][1] - y
    return 2 if any((u - x) * dy != (v - y) * dx for u, v in points[2:]) else 1


def center(points):
    if not points:
        return None
    return tuple(sum(axis, ZERO) / len(points) for axis in zip(*points, strict=True))


def sign_region(function, wanted):
    """Свидетель строгого знака либо равенства, с вершинами замыкания."""
    if wanted == "+":
        limits = (function,)
    elif wanted == "-":
        limits = (function.negate(),)
    else:
        limits = (function, function.negate())
    closure = vertices(limits)
    candidate = center(closure)
    witness = candidate if candidate is not None and sign(function(*candidate)) == wanted else None
    return closure, witness


def leader_set(functions, s, r):
    values = {name: fn(s, r) for name, fn in functions.items()}
    top = max(values.values())
    return tuple(name for name, value in values.items() if value == top)


def joint_region(functions, leaders):
    """Область, где в лидерах ровно указанные книги, включая ничьи."""
    lead = functions[leaders[0]]
    ties = tuple(lead.minus(functions[m]) for m in leaders[1:])
    lower = tuple(lead.minus(fn) for m, fn in functions.items() if m not in leaders)
    closed = vertices((*ties, *(d.negate() for d in ties), *lower))
    witness = center(closed)
    if witness is not None and not all(d(*witness) > 0 for d in lower):
        witness = None
    return closed, witness


def axis_threshold(intercept, slope):
    if not slope:
        return ("ALL_EQUAL" if not intercept else "CONSTANT_SIGN", None)
    root = -F(intercept, slope)
    return ("IN_SQUARE" if 0 <= root <= 1 else "OUTSIDE_SQUARE", root)
