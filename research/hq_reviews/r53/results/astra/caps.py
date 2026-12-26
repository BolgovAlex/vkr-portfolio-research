"""Точные границы разности равновзвешиваемых ошибок при ограничении доли одной акции"""

from dataclasses import dataclass
from fractions import Fraction as F

from scoring import security, sign, weighted
from source import check


@dataclass(frozen=True)
class Piece:
    left: F
    right: F
    slope: F
    intercept: F
    top: tuple[int, ...]
    next_i: int

    def value(self, u):
        return self.intercept + self.slope*u

    def weights(self, u, n):
        check(self.left <= u <= self.right, "cap")
        w = [F(0)]*n
        for i in self.top:
            w[i] = u
        w[self.next_i] = 1-u*len(self.top)
        return w


def pieces(d, side):
    n = len(d)
    order = sorted(range(n), key=d.__getitem__, reverse=side == "upper")
    segments = []
    for k in range(n-1, 0, -1):
        top = tuple(order[:k])
        pivot = order[k]
        slope = sum((d[i]-d[pivot] for i in top), F(0))
        line = Piece(F(1, k+1), F(1, k), slope, d[pivot], top, pivot)
        if segments:
            check(segments[-1].value(line.left) == line.value(line.left), "join")
        segments.append(line)
    return segments


def zeros(segments):
    points = []
    for piece in segments:
        if piece.slope:
            u = -piece.intercept/piece.slope
            if piece.left <= u <= piece.right:
                points.append(u)
        elif not piece.intercept:
            points.extend((piece.left, piece.right))
    if not points:
        return None, None
    return min(points), max(points)


def at(lines, cap):
    return next(s for s in lines if s.left <= cap <= s.right)


def calculate_caps(sample, deltas):
    rows, touches, weights, actual = [], [], [], []
    for metric, d in deltas.items():
        edges = {side: pieces(d, side) for side in ("lower", "upper")}
        for side, lines in edges.items():
            for line in lines:
                rows.append(dict(metric=metric, side=side, cap_from=line.left, cap_to=line.right,
                                 slope=line.slope, intercept=line.intercept,
                                 gap_from=line.value(line.left), gap_to=line.value(line.right),
                                 at_cap=" ".join(sample.symbols[i] for i in line.top),
                                 residual=sample.symbols[line.next_i]))
            first, last = zeros(lines)
            touches.append(dict(metric=metric, side=side, sign_uniform=sign(lines[0].value(lines[0].left)),
                                sign_at_one=sign(lines[-1].value(F(1))),
                                status="ATTAINED" if first is not None else "IMPOSSIBLE",
                                first=first, last=last))
            if first is not None:
                w = at(lines, first).weights(first, len(d))
                check(sum(w) == 1 and weighted(d, w) == 0, metric)
                for i, wi in enumerate(w):
                    weights.append(dict(metric=metric, side=side, cap=first,
                                        **security(sample, i), weight=wi, contribution=wi*d[i]))
        for model, book in sample.books.items():
            w = book.weights()
            u, g = max(w), weighted(d, w)
            lo, hi = [at(edges[s], u).value(u) for s in ("lower", "upper")]
            check(lo <= g <= hi, (model, metric))
            actual.append(dict(metric=metric, model=model, cap=u, lower=lo, actual=g, upper=hi))
    return dict(bounds=rows, contacts=touches, witnesses=weights, actual_caps=actual)
