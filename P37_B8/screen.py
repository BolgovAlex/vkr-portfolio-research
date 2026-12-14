"""Exact chord screen. Working coordinates are integer endpoints on [0,1].

Rank zero is the best key. The streaming input is ordered WORST to BEST.
The terminal solution includes the fallback bit even if the lots equal S.
"""
from fractions import Fraction as Q
from math import lcm
from operator import itemgetter
from bisect import bisect_right
from itertools import pairwise
from pathlib import Path
import sys
import hashlib

BASE = Path(__file__).resolve().parents[1]
if hashlib.sha256((BASE/"P37_B6/component.py").read_bytes()).hexdigest() != (
        "fa6b5099bf66c01ccc08e069aed5521c204af42ff2758a283996294adfe6dba9"):
    raise ValueError("B6 version")
sys.path.insert(0, str(BASE))
from P37_B6 import component as b6
sys.path.pop(0)

ZERO, ONE = Q(0), Q(1)
X, Y = itemgetter(0), itemgetter(1)


def rational(v):
    if type(v) not in (int, Q):
        raise TypeError("expected int or Fraction")
    return Q(v)


def local(lines, a):
    """Multiply both local endpoints and e by a.denominator."""
    if not a:
        return lines
    k, n = a.numerator, a.denominator
    return tuple(((n-k)*u+k*v, n*v) for u, v in lines)


def describe(lines):
    left = min(lines, key=X)
    right = min(lines, key=Y)
    chord = (left[0], right[1])
    # A common minimizer implies exact affinity. Keep the two canonical
    # endpoint minimizers separately for U even when there are ties.
    common = left == chord or right == chord or chord in lines
    return chord, (left,) if left == right else (left, right), common


def clip(lines, base, *, strict=False, gate=None):
    """Intersection of all line >= base (or >) and optional line > gate.

    Returns lo, hi, membership of hi. Singleton intersections are allowed.
    """
    lo, hi, lc, hc = ZERO, ONE, True, True
    for b, c, open_ in ((base[0], base[1], strict), (gate, gate, True)):
        if b is None:
            continue
        for x, y in lines:
            l, r = x-b, y-c
            fail_l = l < 0 or (open_ and not l)
            fail_r = r < 0 or (open_ and not r)
            if fail_l and fail_r:
                return None
            if fail_l:
                t = Q(-l, r-l)
                if t > lo:
                    lo, lc = t, not open_
                elif t == lo and open_:
                    lc = False
            if fail_r:
                t = Q(l, l-r)
                if t < hi:
                    hi, hc = t, not open_
                elif t == hi and open_:
                    hc = False
            if lo > hi or (lo == hi and not (lc and hc)):
                return None
    return lo, hi, hc


def shift(line, delta):
    return line[0]+delta, line[1]+delta


class Edge:
    def __init__(self):
        self.right = self.sample = None

    def add(self, interval):
        if interval is not None:
            lo, hi, attained = interval
            if self.right is None or self.right < (hi, attained):
                self.right = (hi, attained)
                self.sample = hi if attained else (lo+hi)/2

    def below(self, line, e):
        self.add(clip(((-line[0], -line[1]),), (-e, -e)))


class Endpoint:
    """Online selection in strictly improving key order."""
    def __init__(self, e):
        self.e = e
        self.top = self.w = self.anchor = None

    def accept(self, rank, lines):
        score = min(lines, key=Y)[1]
        if self.top is None or score > self.top:
            self.top = score
        if score > self.e and self.top-score <= self.e:
            self.w, self.anchor = rank, lines


class Filter:
    def __init__(self, endpoint, a):
        self.a, self.e, self.w = a, endpoint.e*a.denominator, endpoint.w
        self.low, self.high = Edge(), Edge()
        self.kept = self.singletons = 0
        if self.w is not None:
            self.chord, self.u, _ = describe(local(endpoint.anchor, a))
            self.cut = shift(self.chord, -self.e)
            self.high.below(self.chord, self.e)
            for u in self.u:
                self.low.below(u, self.e)

    def visit(self, rank, lines):
        # lines already mapped to local coordinates
        if self.w is None:
            event = clip(lines, (self.e, self.e), strict=True)
            self.low.add(event)
            self.high.add(event)
        else:
            c, _, common = describe(lines)
            if common:
                lines = (c,)
            reach = clip(lines, self.cut)
            if reach is None:
                return False
            self.singletons += int(reach[0] == reach[1])
            if rank != self.w:
                self.high.add(clip(lines, shift(self.chord, self.e), strict=True))
                if rank < self.w:
                    self.high.add(clip(lines, self.cut, gate=self.e))
                for u in self.u:
                    self.low.add(clip(lines, shift(u, self.e), strict=True))
                    if rank < self.w:
                        self.low.add(clip(lines, u, gate=self.e))
        self.kept += 1
        return True

    def finish(self, retained):
        lo, hi = self.low.right, self.high.right
        if lo is not None and (hi is None or lo > hi):
            raise ArithmeticError("invalid bracket")
        if self.w is None or hi is None or lo == hi:
            edge = self.low
            method = "fallback" if self.w is None else "bounds"
        elif lo is not None and lo[0] == hi[0]:
            # The only undecided point. Include every retained key, even
            # those below w. Evaluate the numerators with a common denominator.
            p, q = lo[0].as_integer_ratio()
            point = Endpoint(self.e*q)
            for rank, lines in retained:
                d = min(x*(q-p)+y*p for x, y in lines)
                point.accept(rank, ((d, d),))
            if (point.w != self.w) != lo[1]:
                raise ArithmeticError("endpoint lemma contradicted")
            edge, method = self.low, "point"
        else:
            edge, method = residual(retained, self.w, self.e)
            if ((lo and (edge.right is None or edge.right < lo))
                    or (edge.right and edge.right > hi)):
                raise ArithmeticError("residual outside bracket")

        def back(t):
            return self.a + (1-self.a)*t

        def convert(bound):
            return None if bound is None else (back(bound[0]), bound[1])

        r, hit = edge.right if edge.right else (ZERO, False)
        if r == 1 and hit:
            raise ArithmeticError("terminal winner contradicted")
        return dict(winner=self.w, fallback=self.w is None, left=back(r), closed=not hit,
                    lower=convert(lo), upper=convert(hi), retained=self.kept,
                    contacts=self.singletons, method=method,
                    witness=None if edge.sample is None else back(edge.sample))


def standard(line, e):
    x, y = line
    return Q(x, e), Q(y-x, e)


def upper(lines, e):
    """Integer endpoint version of B6's stack for the all-affine case."""
    lines.sort(key=lambda z: (z[1]-z[0], -z[0]))
    stack = []
    for x, y in lines:
        slope = y-x
        if stack and stack[-1][2] == slope:
            continue
        while stack:
            start, b, m = stack[-1]
            cross = Q(b-x, slope-m)
            if start is None or cross > start:
                break
            stack.pop()
        stack.append((cross if stack else None, x, slope))
    out = []
    for i, (start, x, slope) in enumerate(stack):
        lo = ZERO if start is None else max(start, ZERO)
        hi = ONE if i+1 == len(stack) else min(stack[i+1][0], ONE)
        if lo < hi:
            out.append(b6.Piece(lo, hi, (Q(x, e), Q(slope, e))))
    return out


def residual(retained, w, e):
    """Solve on the entire retained interval, with the original w and all keys."""
    packets = []
    affine = True
    anchor = None
    # Retained iterator is in reverse priority order. Do not retain raw masks.
    for rank, lines in retained:
        if rank == w:
            anchor = len(packets)
        chord, _, common = describe(lines)
        if common:
            packets.append(chord)
        else:
            affine = False
            packets.append(b6.envelope([standard(l, e) for l in lines], lower=True))
    if anchor is None:
        raise ValueError("anchor missing")
    packets.reverse()
    idx = len(packets)-1-anchor
    edge = Edge()

    def scan(g, a, line):
        for x, y, top, better in b6.merge(g, a):
            for l, r, bad in b6.cells(x, y, top, better, line):
                if bad:
                    edge.add((l, r, l == r))

    if affine:
        d = standard(packets[idx], e)
        a = upper(packets[:idx], e)
        scan(upper(packets, e), a, d)
        return edge, "affine"
    for j, p in enumerate(packets):
        if isinstance(p, tuple):
            packets[j] = [b6.Piece(ZERO, ONE, standard(p, e))]
    stats = {"collected": 0}
    tree = b6.Tree(packets, idx, stats)
    for i, (l, r) in enumerate(pairwise(tree.edges)):
        g, a = tree.leaf(i, l, r, stats)
        d = packets[idx][bisect_right(packets[idx], l, key=b6.END)].line
        scan(g, a, d)
    return edge, "B6"


def solve_small(rows, a, e, *, complete):
    """Small rational fixtures. Explicit subinterval [a,1], not auto-narrowing."""
    if complete is not True:
        return None
    a, e = rational(a), rational(e)
    if not ZERO <= a <= ONE or e <= 0:
        raise ValueError("invalid interval or threshold")
    rows = [tuple((rational(x), rational(y)) for x, y in group) for group in rows]
    if not all(rows):
        raise ValueError("no masks")
    unit = lcm(e.denominator, *(v.denominator for group in rows for l in group for v in l))
    rows = [tuple((int(x*unit), int(y*unit)) for x, y in group) for group in rows]
    endpoint = Endpoint(int(e*unit))
    for j in reversed(range(len(rows))):
        endpoint.accept(j, rows[j])
    filt = Filter(endpoint, a)
    kept = []
    for j in reversed(range(len(rows))):
        lines = local(rows[j], a)
        if filt.visit(j, lines):
            kept.append((j, lines))
    result = filt.finish(kept)
    result["keep"] = tuple(j for j, _ in reversed(kept))
    return result
