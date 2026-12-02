"""Exact risk surface and ceiling decisions for a bounded within-sign difference."""

from dataclasses import dataclass
from fractions import Fraction as Q
from functools import lru_cache
from itertools import combinations, pairwise


@dataclass(frozen=True, order=True)
class Line:
    constant: Q
    q: Q

    def at(self, q):
        return self.constant + self.q * q


@dataclass(frozen=True, order=True)
class Plane:
    constant: Q
    q: Q
    delta: Q

    def at(self, q, delta):
        return self.constant + self.q * q + self.delta * delta


ZERO = Line(Q(0), Q(0))
ONE = Line(Q(1), Q(0))


def risk_planes(masses, baseline, affected, negative):
    """The upper risk is the minimum over these supporting planes."""
    a, b = negative
    pair_mass = masses[a] + masses[b]
    changes = [f - base for f, base in zip(affected, baseline, strict=True)]
    shared_change = (masses[a] * changes[a] + masses[b] * changes[b]) / pair_mass
    intercept = sum(m * base for m, base in zip(masses, baseline, strict=True))
    planes = []
    for slope in sorted(set([shared_change, *changes])):
        all_free = sum(m * max(0, d - slope) for m, d in zip(masses, changes, strict=True))
        within_pair = sum(masses[i] * max(0, changes[i] - slope) for i in negative)
        dispersion = within_pair - pair_mass * max(0, shared_change - slope)
        assert dispersion >= 0
        planes.append(Plane(intercept + all_free - dispersion, slope, dispersion))
    return planes


def line_crossing(left, right):
    if left.q == right.q:
        return None
    return (right.constant - left.constant) / (left.q - right.q)


def arrangement(cases, alpha):
    """All q coordinates where the threshold lines can change their order."""
    lines = {ZERO, ONE}
    breaks = {Q(0), Q(1)}
    for rows in cases.values():
        for row in rows:
            for plane in row['planes']:
                if plane.delta > 0:
                    lines.add(Line((alpha - plane.constant) / plane.delta, -plane.q / plane.delta))
                elif plane.q:
                    q = (alpha - plane.constant) / plane.q
                    if 0 < q < 1:
                        breaks.add(q)
    for left, right in combinations(lines, 2):
        q = line_crossing(left, right)
        if q is not None and 0 < q < 1 and 0 <= left.at(q) <= 1:
            breaks.add(q)
    return sorted(breaks), sorted(lines)


def passing_radius(planes, q, alpha):
    """Largest admitted delta for one row; None means even delta=0 fails."""
    thresholds = []
    for plane in planes:
        if plane.delta > 0:
            thresholds.append(Line((alpha - plane.constant) / plane.delta, -plane.q / plane.delta))
        elif plane.at(q, 0) <= alpha:
            return ONE
    if not thresholds:
        return None
    highest = max(thresholds, key=lambda line: line.at(q))
    if highest.at(q) < 0:
        return None
    return highest if highest.at(q) < 1 else ONE


def ceiling_rule(cases, q, alpha):
    """Descending maximum ceilings and their inclusive upper radius in delta."""
    result = []
    covered = -1
    for cap in sorted(cases, reverse=True):
        radii = [passing_radius(row['planes'], q, alpha) for row in cases[cap]]
        if None in radii:
            continue
        common = min(radii, key=lambda line: line.at(q))
        radius = common.at(q)
        if radius > covered:
            result.append((cap, common))
            covered = radius
            if covered == 1:
                return result
    raise ValueError("No ceiling admitted through delta=1")


def numeric_rule(rule, q):
    """Evaluate the band on a boundary, omitting collapsed or empty steps."""
    numeric = []
    previous = -1
    for cap, line in rule:
        value = min(line.at(q), 1)
        if value >= 0 and value > previous:
            numeric.append((cap, value))
            previous = value
    return numeric


def midpoint_samples(points):
    values = set(points)
    values.update((a + b) / 2 for a, b in pairwise(sorted(values)))
    return sorted(values)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


@lru_cache(maxsize=2048)
def feasible_vertices(masses, negative, q, delta):
    """Independent vertex oracle in the original three conditional rates."""
    constraints = []
    for i in range(3):
        axis = tuple(int(i == k) for k in range(3))
        constraints.append((axis, Q(1)))
        constraints.append((tuple(-x for x in axis), Q(0)))
    a, b = negative
    gap = tuple(int(i == a) - int(i == b) for i in range(3))
    constraints.extend([(gap, delta), (tuple(-x for x in gap), delta)])
    vertices = set()
    for (n1, bound1), (n2, bound2) in combinations(constraints, 2):
        n1_x_n2 = cross(n1, n2)
        det = dot(masses, n1_x_n2)
        if det == 0:
            continue
        n2_x_m, m_x_n1 = cross(n2, masses), cross(masses, n1)
        rates = tuple((q * n1_x_n2[i] + bound1 * n2_x_m[i] + bound2 * m_x_n1[i]) / det
                      for i in range(3))
        if all(dot(normal, rates) <= bound for normal, bound in constraints):
            assert dot(masses, rates) == q
            vertices.add(rates)
    if not vertices:
        raise ValueError(f"No feasible law for q={q}, delta={delta}")
    return sorted(vertices)
