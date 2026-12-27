"""Точная проверка заданной грани, точки и множителей без выбора портфеля"""

from fractions import Fraction as Q
from typing import NamedTuple

N = 16
F, U, V = Q(3, 10000), Q(1, 10), Q(4, 5)
Z, ONE = Q(0), Q(1)


class Refusal(ValueError):
    def __init__(self, key, status="STOP"):
        super().__init__(key)
        self.key, self.status = key, status


def require(ok, key, status="STOP"):
    if not ok:
        raise Refusal(key, status)


def exact(x):
    require(type(x) in (int, Q), "EXACT_RATIONAL_REQUIRED")
    return Q(x)


def dot(a, b):
    return sum((x*y for x, y in zip(a, b, strict=True)), Z)


class Face(NamedTuple):
    # Знак сделки и касания границ задаются независимо
    sign: tuple
    low: tuple
    cap: tuple
    total: bool


class Basis(NamedTuple):
    rank: int
    augmented: int
    free: tuple
    origin: tuple
    columns: tuple
    dependent: tuple
    conflict: str

    @property
    def dimension(self):
        return None if self.conflict else len(self.free)

    def lift(self, y, vector=False):
        require(not self.conflict, "INCONSISTENT/" + self.conflict)
        require(len(y) == len(self.free), "COORDINATE_SIZE")
        y = tuple(map(exact, y))
        return tuple((Z if vector else p) + sum((a*d[i] for a, d in zip(y, self.columns)), Z)
                     for i, p in enumerate(self.origin))

    def coordinates(self, w, vector=False):
        require(len(w) == len(self.origin), "POINT_SIZE")
        w = tuple(map(exact, w))
        y = tuple(w[i] for i in self.free)
        require(self.lift(y, vector) == w, "NOT_TANGENT" if vector else "OFF_AFFINE_SPACE")
        return y

    def box(self, center, radii):
        """Точная оболочка каждой исходной координаты для прямоугольника параметров"""
        w = self.lift(center)
        r = tuple(map(exact, radii))
        require(len(r) == len(self.free) and all(t >= 0 for t in r), "BOX")
        bounds = []
        for i, v in enumerate(w):
            width = dot(r, (abs(col[i]) for col in self.columns))
            bounds.append((v - width, v + width))
        return tuple(bounds)


def reduce_rows(equations, size):
    """Исключение по коэффициентам, правая часть переносится теми же операциями"""
    pivots, dependent, conflict = {}, [], ""
    for name, row, rhs in equations:
        require(len(row) == size, "ROW_SIZE")
        r = [exact(v) for v in (*row, rhs)]
        for j, p in pivots.items():
            if r[j]:
                r = [v - r[j]*a for v, a in zip(r, p)]
        j = next((i for i in range(size) if r[i]), None)
        if j is None:
            if r[-1]:
                conflict = conflict or name
            else:
                dependent.append(name)
            continue
        r = [x / r[j] for x in r]
        for k, p in pivots.items():
            if p[j]:
                pivots[k] = [v - p[j]*a for v, a in zip(p, r)]
        pivots[j] = r
    rank = len(pivots)
    if conflict:
        return Basis(rank, rank + 1, (), (), (), tuple(dependent), conflict)
    free = tuple(i for i in range(size) if i not in pivots)
    origin = tuple(pivots[i][-1] if i in pivots else Z for i in range(size))
    cols = tuple(tuple(-pivots[i][j] if i in pivots else Q(i == j) for i in range(size))
                 for j in free)
    return Basis(rank, rank, free, origin, cols, tuple(dependent), "")


def validate(c, e, face):
    require(len(c) == len(face.sign) == len(face.low) == len(face.cap) == N, "SHAPE")
    require(all(type(s) is int and s in (-1, 0, 1) for s in face.sign), "SIDE")
    require(all(type(t) is bool for t in (*face.low, *face.cap, face.total)), "ACTIVITY")
    require(exact(e) >= 0 and all(exact(v) >= 0 for v in c) and e + sum(c) <= 1, "INITIAL")


def equations(c, e, face):
    validate(c, e, face)
    eq = [("budget", (ONE, *(F*s for s in face.sign)), ONE - F*e + F*dot(face.sign, c))]
    for i, side in enumerate(face.sign):
        unit = tuple(Q(i == j) for j in range(N))
        if not side and not face.low[i]:
            eq.append((f"hold/{i+1}", (Z, *unit), c[i]))
        if face.low[i]:
            eq.append((f"zero/{i+1}", (Z, *unit), Z))
        if face.cap[i]:
            eq.append((f"cap/{i+1}", (-U, *unit), Z))
    if face.total:
        eq.append(("total", (-V, *([ONE]*N)), Z))
    return eq


def basis(c, e, face):
    return reduce_rows(equations(c, e, face), N + 1)


class Dual(NamedTuple):
    lam: Q
    alpha: tuple
    beta: tuple
    h: Q
    z: tuple


def two_bounds(rows):
    """Точное исключение h в системе a*lambda+b*h <= c"""
    above, below, single = [], [], []
    for row in rows:
        a, b, c = map(exact, row)
        if b:
            (above if b > 0 else below).append((-a/b, c/b))
        else:
            single.append((a, c))
    for m, k in below:
        for n, t in above:
            single.append((m - n, t - k))
    require(all(a or c >= 0 for a, c in single), "DUAL_EMPTY", "UNKNOWN")
    lower = [c/a for a, c in single if a < 0]
    upper = [c/a for a, c in single if a > 0]

    def choose(lo, hi):
        require(bool(lo), "MISSING_DUAL_LOWER")
        if not hi:
            return max(lo)
        left, right = max(lo), min(hi)
        require(left <= right, "DUAL_EMPTY", "UNKNOWN")
        return (left + right)/2

    lam = choose(lower, upper)
    h = choose([m*lam + k for m, k in below], [m*lam + k for m, k in above])
    require(all(a*lam + b*h <= c for a, b, c in rows), "DUAL_PROJECTION")
    return lam, h


def recover(face, q, g):
    """Верхние множители на пересечениях исключаются через границы их суммы"""
    rows = [(-ONE, Z, Z), (Z, -ONE, -F*q)]
    if not face.total:
        rows.append((ONE, Z, Z))
    traded, held = [], []
    for i, side in enumerate(face.sign):
        if face.cap[i]:
            (traded if side else held).append(i)
            rows.append((ONE, side if side else -1, g[i]))
        elif face.low[i]:
            rows.append((-ONE, -side if side else -1, -g[i]))
        else:
            # При сделке это равенство, при удержании две разные границы
            rows.extend([(ONE, side if side else -1, g[i]),
                         (-ONE, -side if side else -1, -g[i])])
    # D = dc + dl*lambda + dh*h есть необходимая сумма beta на удержанных потолках
    dc = -q/U - sum(g[i] for i in traded)
    dl = len(traded) - V/U
    dh = ONE/(F*U) + sum(face.sign[i] for i in traded)
    rows.append((dl + len(held), dh - len(held), sum(g[i] for i in held) - dc))
    prefix = Z
    rows.append((-dl, -dh, dc))
    for k, gi in enumerate(sorted((g[i] for i in held), reverse=True), 1):
        prefix += gi
        rows.append((-dl - k, -dh - k, dc - prefix))
    lam, h = two_bounds(rows)
    beta, alpha, z = [Z]*N, [Z]*N, [Z]*N
    for i in traded:
        beta[i] = g[i] - lam - face.sign[i]*h
    lower = {i: max(Z, g[i] - lam - h) for i in held}
    width = {i: g[i] - lam + h - lower[i] for i in held}
    left = dc + dl*lam + dh*h - sum(lower.values())
    capacity = sum(width.values(), Z)
    require(0 <= left <= capacity, "CAP_SUM")
    for i in held:
        beta[i] = lower[i] + (left*width[i]/capacity if capacity else Z)
    for i in range(N):
        if face.sign[i]:
            z[i] = Q(face.sign[i])
        elif face.low[i]:
            z[i] = ONE
        else:
            z[i] = (g[i] - lam - beta[i])/h
        if face.low[i]:
            alpha[i] = lam + h*z[i] - g[i]
    return Dual(lam, tuple(alpha), tuple(beta), h, tuple(z))



def build(key, labels: list[str], total, c, e):
    """Единственная заявленная грань, без замены на соседнюю"""
    from .common import Reject, require as guard
    valid = ("zero", "buy", "sell", "hold", "cap+", "cap-", "cap_hold")
    guard(type(labels) is list and len(labels) == N and type(total) is bool
          and all(v in valid for v in labels), key, "face fields")
    sign = tuple(1 if v in ("buy", "cap+") else -1 if v in ("sell", "cap-")
                 or (v == "zero" and c[i] > 0) else 0 for i, v in enumerate(labels))
    face = Face(sign, tuple(v == "zero" for v in labels),
                tuple(v.startswith("cap") for v in labels), total)
    try:
        space = basis(c, e, face)
    except Refusal as err:
        raise Reject(key, err.key, err.status) from err
    guard(not space.conflict, key + (space.conflict,), "inconsistent equalities")
    return face, space


def signature(space):
    return dict(rank=space.rank, dimension=space.dimension, free=list(space.free),
                dependent=list(space.dependent))


def classify(key, x, d, c, e):
    """Распознавание одной грани перед уточнением"""
    from decimal import Decimal as D
    from .common import Reject

    def check(ok, where, reason):
        if not ok:
            raise Reject(where, reason, "UNKNOWN")

    def decimal(t):
        return D(t.numerator)/D(t.denominator)

    A = 1-decimal(F)*(e+sum(d))
    tol = D("1e-11")
    check(A > 0 and sum(x) <= decimal(V)*A + tol, key, "infeasible total")
    labels = []
    for j, (v, t) in enumerate(zip(x, c)):
        check(0 <= v <= decimal(U)*A + tol, key+(j,), "infeasible position")
        at_cap, held = abs(v-decimal(U)*A) <= tol, abs(v-t) <= tol
        if abs(v) <= tol:
            label = "zero"
        elif at_cap:
            label = "cap_hold" if held else ("cap+" if v > t else "cap-")
        else:
            label = "hold" if held else ("buy" if v > t else "sell")
        labels.append(label)
    return labels, abs(sum(x)-decimal(V)*A) <= tol
