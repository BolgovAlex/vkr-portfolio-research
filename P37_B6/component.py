"""Rightmost connected component for J1. Values in units e, line = (b, a).

Input order is the strict priority order. A row is (immutable package id,
tuple of signed name contributions vs its own matched control). The id of
the default package may also appear as a normal package. Compare flags too.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import groupby, pairwise
from operator import attrgetter

ZERO, ONE = Q(0), Q(1)
EPS_USD = Q(1, 10**9)


@dataclass(frozen=True)
class Piece:
    lo: Q
    hi: Q
    line: tuple


@dataclass(frozen=True)
class Result:
    winner: tuple
    left: Q
    closed: bool
    witness: Q | None
    other: tuple | None
    reason: str
    isolated: bool
    mask: str
    stats: dict


def rational(x):
    if type(x) not in (int, Q):
        raise TypeError("int or Fraction required")
    return Q(x) if type(x) is int else x


def path(h, j, packages):
    """From per-share USD to signed lines. Packages ordered by fixed key."""
    if len(h) != len(j):
        raise ValueError("coefficient dimension")
    ends = tuple((rational(x) / EPS_USD, rational(y) / EPS_USD) for x, y in zip(h, j))
    result = []
    for name, lots, matched in packages:
        if len(lots) != len(ends) or len(matched) != len(ends):
            raise ValueError("lot dimension")
        if any(type(x) is not int or x < 0 for x in (*lots, *matched)):
            raise ValueError("invalid lot")
        terms = tuple(((q-m)*x, (q-m)*(y-x)) for q, m, (x, y) in zip(lots, matched, ends))
        result.append((name, terms))
    return result


def value(line, t):
    return line[0] + line[1] * t


def masks(terms):
    b = sum((x for x, _ in terms), ZERO)
    a = sum((x for _, x in terms), ZERO)
    return [(b, a)] + [(b-x, a-y) for x, y in terms]


def direct(rows, t, fallback="S"):
    """Linear direct selection, independent of all envelope data."""
    t = rational(t)
    if not ZERO <= t <= ONE:
        raise ValueError("outside [0,1]")
    scores = []
    for _, terms in rows:
        signed = [value(line, t) for line in terms]
        scores.append(sum(signed, ZERO) - max([ZERO] + signed))
    return select(rows, scores, fallback)


def select(rows, scores, fallback):
    g = max(scores, default=ZERO)
    if g <= ONE:
        return (fallback, True), None
    i = next(i for i, d in enumerate(scores) if d > ONE and g <= d + ONE)
    return (rows[i][0], False), i


def envelope(lines, lo=ZERO, hi=ONE, *, lower=False):
    """Sorted slopes and monotone stack, then clip to [lo, hi].

    Zero-width pieces are unnecessary for values, even at a multiway tie.
    Each tuple in stack records (first active t, original line).
    """
    if not lines:
        return []
    ordered = sorted(lines, key=lambda z: (z[1], -z[0]), reverse=lower)
    stack = []
    for b, a in ordered:
        if stack and a == stack[-1][1][1]:
            continue
        while stack:
            start, (d, c) = stack[-1]
            cross = (d - b) / (a - c)
            if start is None or cross > start:
                break
            stack.pop()
        stack.append((cross if stack else None, (b, a)))
    pieces = []
    for i, (start, line) in enumerate(stack):
        l = lo if start is None else max(lo, start)
        r = hi if i+1 == len(stack) else min(hi, stack[i+1][0])
        if l < r:
            pieces.append(Piece(l, r, line))
    return pieces


def mask_status(terms, pieces):
    """Distinguish a kink, a change of endpoint tie-break and a pure tie."""
    if len(pieces) > 1:
        return "switch"
    lines = masks(terms)
    def argmin(t):
        values = [value(line, t) for line in lines]
        best = min(values)
        return [i for i, v in enumerate(values) if v == best]
    left, right = argmin(ZERO), argmin(ONE)
    if left[0] != right[0]:
        return "endpoint-switch"
    return "endpoint-tie" if left != right else "fixed"


def unique(xs):
    return [v for v, _ in groupby(sorted(xs))]


END = attrgetter("hi")


class Tree:
    """Root at 1. Each node stores local upper hulls for G and A."""
    def __init__(self, packets, w, stats):
        self.edges = unique([ZERO] + [p.hi for group in packets for p in group])
        self.base = 1 << (len(self.edges)-2).bit_length()
        self.nodes = [([], []) for _ in range(2*self.base)]
        for i, group in enumerate(packets):
            for p in group:
                left = self.base + bisect_left(self.edges, p.lo)
                right = self.base + bisect_left(self.edges, p.hi)
                while left < right:
                    if left % 2:
                        self.add(left, p.line, w is not None and i < w)
                        left += 1
                    if right % 2:
                        right -= 1
                        self.add(right, p.line, w is not None and i < w)
                    left //= 2
                    right //= 2
        stats["leaves"] = len(self.edges) - 1
        stats["copies_G"] = sum(len(g) for g, _ in self.nodes)
        stats["copies_A"] = sum(len(a) for _, a in self.nodes)
        for k, (g, a) in enumerate(self.nodes):
            self.nodes[k] = (envelope(g), envelope(a))
        stats["node_G"] = sum(len(g) for g, _ in self.nodes)
        stats["node_A"] = sum(len(a) for _, a in self.nodes)

    def add(self, node, line, better):
        g, a = self.nodes[node]
        g.append(line)
        if better:
            a.append(line)

    @staticmethod
    def collect(hull, lo, hi, dest):
        # No copying tails of hulls or repeated scans of old breakpoints.
        j = bisect_right(hull, lo, key=END)
        while j < len(hull) and hull[j].lo < hi:
            dest.append(hull[j].line)
            j += 1

    def leaf(self, index, lo, hi, stats):
        g, a = [], []
        k = self.base + index
        while k:
            g_node, a_node = self.nodes[k]
            self.collect(g_node, lo, hi, g)
            self.collect(a_node, lo, hi, a)
            k //= 2
        stats["collected"] += len(g) + len(a)
        return envelope(g, lo, hi), envelope(a, lo, hi)


def merge(g, a):
    """Common subdivision of G,A on a single leaf. Both are continuous."""
    if not a:
        for p in g:
            yield p.lo, p.hi, p.line, None
        return
    i, j = 0, 0
    while i < len(g) and j < len(a):
        u, v = g[i], a[j]
        yield max(u.lo, v.lo), min(u.hi, v.hi), u.line, v.line
        i += u.hi <= v.hi
        j += v.hi <= u.hi


def cells(lo, hi, g, a, w):
    """A closed segment split at all and only needed affine comparisons."""
    cuts = [lo, hi]

    def cut(b, slope):
        if slope:
            root = -b / slope
            if lo < root < hi:
                cuts.append(root)

    if w is None:
        cut(g[0]-ONE, g[1])
    else:
        cut(w[0]-ONE, w[1])
        cut(g[0]-w[0]-ONE, g[1]-w[1])
        if a is not None:
            cut(a[0]-ONE, a[1])
            cut(g[0]-a[0]-ONE, g[1]-a[1])

    def violation(t):
        top = value(g, t)
        if w is None:
            return "admitted" if top > ONE else None
        score = value(w, t)
        if score <= ONE:
            return "threshold"
        if top > score + ONE:
            return "gap"
        if a is not None and value(a, t) > ONE and top <= value(a, t) + ONE:
            return "priority"
        return None

    yield lo, lo, violation(lo)
    for x, y in pairwise(unique(cuts)):
        yield x, y, violation((x+y)/2)
        yield y, y, violation(y)


def solve(rows, *, complete, fallback="S"):
    """Return None if coverage is unknown. Masks and priorities are frozen.

    Input ids must identify different lot vectors unambiguously. A witness
    proves a change, while the full sweep proves maximality.
    """
    if complete is not True:
        return None
    rows = [(name, tuple((rational(b), rational(a)) for b, a in terms))
            for name, terms in rows]
    winner, w = direct(rows, ONE, fallback)
    packets = [envelope(masks(terms), lower=True) for _, terms in rows]
    stats = dict(n=len(rows), masks=sum(1+len(t) for _, t in rows),
                 K=sum(map(len, packets)), collected=0, pieces=0, cells=0)
    if not rows:
        return Result(winner, ZERO, True, None, None, "constant", False, "n/a", stats)
    # Finish all work proportional to the raw mask count during preparation.
    mask = mask_status(rows[w][1], packets[w]) if w is not None else "n/a"
    tree = Tree(packets, w, stats)
    last = last_open_end = None
    for i, (lo, hi) in enumerate(pairwise(tree.edges)):
        g, a = tree.leaf(i, lo, hi, stats)
        active = None
        if w is not None:
            pieces = packets[w]
            active = pieces[bisect_right(pieces, lo, key=END)].line
        for start, stop, top, better in merge(g, a):
            stats["pieces"] += 1
            for x, y, fail in cells(start, stop, top, better, active):
                stats["cells"] += 1
                if fail is not None:
                    last = x, y, fail
                    if x < y:
                        last_open_end = y
    if last is None:
        return Result(winner, ZERO, True, None, None, "constant", False, mask, stats)
    x, y, reason = last
    closed = x < y
    isolated = not closed and last_open_end != y
    witness = (x+y)/2 if closed else y
    # The highest score need not identify the key-selected challenger.
    # Work from the K pieces, even if p is much larger than K.
    def decision(t):
        values = [value(group[bisect_left(group, t, key=END)].line, t) for group in packets]
        return select(rows, values, fallback)[0]

    other = decision(witness)
    if other == winner or (decision(y) == winner) != closed:
        raise ArithmeticError("boundary or witness inconsistent with envelope selection")
    return Result(winner, y, closed, witness, other, reason, isolated, mask, stats)
