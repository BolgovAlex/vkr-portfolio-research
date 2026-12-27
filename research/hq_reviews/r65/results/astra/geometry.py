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
        if not side:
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


def primal(point, c, e, face):
    """Возвращаемся к модулям, без доверия к редуцированным уравнениям"""
    validate(c, e, face)
    require(len(point) == N + 1, "POINT_SIZE")
    a, *x = map(exact, point)
    require(a > 0, "NONPOSITIVE_CAPITAL")
    turnover = e + sum(abs(t - old) for t, old in zip(x, c, strict=True))
    require(a + F*turnover == 1, "ABS_BUDGET")
    for i, (t, old) in enumerate(zip(x, c)):
        require(0 <= t <= U*a, f"POSITION/{i+1}")
        require((t > old) - (t < old) == face.sign[i], f"SIDE/{i+1}")
        require(face.low[i] == (t == 0) and face.cap[i] == (t == U*a), f"BOUND/{i+1}")
    require(sum(x) <= V*a and face.total == (sum(x) == V*a), "TOTAL")
    return turnover


def pullback(space, center, returns) -> dict:
    """Градиент и гессиан среднего логарифма в точке, заданной снаружи"""
    require(len(returns) == 60 and all(len(r) == N for r in returns), "SCENARIO_SHAPE")
    require(all(exact(v) >= -1 for r in returns for v in r), "RETURN")
    rows = tuple((ONE, *r) for r in returns)
    w = space.lift(center)
    gross = tuple(dot(row, w) for row in rows)
    require(min(gross) > 0, "NONPOSITIVE_GROSS")
    slopes = tuple(tuple(dot(row, col) for col in space.columns) for row in rows)
    normalized = tuple(tuple(t/g for t in v) for v, g in zip(slopes, gross))
    n = len(rows)
    columns = tuple(zip(*normalized))
    gradient = tuple(sum(col)/n for col in columns)
    hessian = tuple(tuple(-dot(i, j)/n for j in columns) for i in columns)
    projected_rank = reduce_rows(((str(i), row, Z) for i, row in enumerate(slopes)),
                                 len(columns)).rank
    return dict(point=w, gross=gross, slopes=slopes, gradient=gradient, hessian=hessian,
                projected_rank=projected_rank)


class Dual(NamedTuple):
    lam: Q
    alpha: tuple
    beta: tuple
    h: Q
    z: tuple


def averages(returns, gross):
    q = sum((ONE/t for t in gross), Z)/len(gross)
    g = tuple(sum((v/t for v, t in zip(col, gross)), Z)/len(gross) for col in zip(*returns))
    return q, g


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


def audit(point, c, e, face, returns, dual):
    """Проверка исходной задачи без вызова basis, pullback или recover"""
    turnover = primal(point, c, e, face)
    a, *x = point
    require(len(returns) == 60 and all(len(r) == N for r in returns), "SCENARIO_SHAPE")
    require(all(exact(t) >= -1 for row in returns for t in row), "RETURN")
    gross = tuple(a + dot(r, x) for r in returns)
    require(min(gross) > 0, "NONPOSITIVE_GROSS")
    lam, alpha, beta, h, z = dual
    require(len(alpha) == len(beta) == len(z) == N, "DUAL_SIZE")
    for v in (lam, h, *alpha, *beta, *z):
        exact(v)
    require(lam >= 0 and lam*(V*a - sum(x)) == 0, "LAMBDA", "UNKNOWN")
    q = sum(ONE/v for v in gross)/60
    require(h == F*(q + V*lam + U*sum(beta)) and h > 0, "FEE_DUAL", "UNKNOWN")
    for i in range(N):
        require(alpha[i] >= 0 and beta[i] >= 0 and alpha[i]*x[i] == beta[i]*(U*a-x[i]) == 0,
                f"COMPLEMENT/{i+1}", "UNKNOWN")
        change = x[i] - c[i]
        require(abs(z[i]) <= 1 and z[i]*change == abs(change), f"SUBGRADIENT/{i+1}", "UNKNOWN")
        gi = sum(row[i]/v for row, v in zip(returns, gross))/60
        require(gi - lam - beta[i] + alpha[i] == h*z[i], f"STATIONARITY/{i+1}", "UNKNOWN")
    # Полный ранг разностей доказывает инъективность всех сценарных множителей
    differences = (tuple(v - u for u, v in zip(returns[0], row)) for row in returns[1:])
    rank = reduce_rows(((str(j), r, Z) for j, r in enumerate(differences)), N).rank
    return dict(turnover=turnover, gross_min=min(gross), scenario_rank=1 + rank,
                kkt=True, unique=True if rank == N else "UNKNOWN")


def certify(c, e, face, returns, point):
    """Отчет по одному точному свидетельству, без заявок, уточнения или округления"""
    out: dict = dict(status="UNKNOWN", lots="UNKNOWN", unique="UNKNOWN", kkt="UNKNOWN")
    try:
        space = basis(c, e, face)
        out.update(rank=space.rank, dimension=space.dimension, augmented=space.augmented,
                   dependent=space.dependent)
        require(not space.conflict, "INCONSISTENT/" + space.conflict)
        primal(point, c, e, face)
        center = space.coordinates(point)
        local = pullback(space, center, returns)
        out.update(projected_rank=local["projected_rank"], center=center,
                   stationary=not any(local["gradient"]))
        require(out["stationary"], "TANGENT_GRADIENT", "UNKNOWN")
        q, g = averages(returns, local["gross"])
        dual = recover(face, q, g)
        out.update(dual=dual)
        out.update(audit(point, c, e, face, returns, dual))
        require(out["unique"] is True, "GLOBAL_RANK", "UNKNOWN")
        require(out["projected_rank"] == space.dimension, "TANGENT_RANK", "UNKNOWN")
        out.update(status="OK", reason="EXACT_CONTINUOUS")
    except Refusal as err:
        out.update(status=err.status, reason=err.key)
    return out
