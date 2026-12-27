"""Одна траектория барьерного метода и одно уточнение выбранной грани"""
from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN
from fractions import Fraction as Q

from .common import FEE, U, V, Reject, face_basis
from .proof import check


def decimal(q):
    return D(q.numerator)/D(q.denominator)


def dot(a, b):
    return sum((x*y for x, y in zip(a, b, strict=True)), D(0))


def solve(key, H, rhs):
    """Исключение с выбором строки, одна или несколько правых частей"""
    n = len(H)
    a = [row+v for row, v in zip(H, rhs, strict=True)]
    for j in range(n):
        k = max(range(j, n), key=lambda k: abs(a[k][j]))
        a[j], a[k] = a[k], a[j]
        check(a[j][j] != 0, key, "singular Newton system")
        for i in range(j+1, n):
            t = a[i][j]/a[j][j]
            if t:
                for m in range(j+1, len(a[i])):
                    a[i][m] -= t*a[j][m]
    x = [[] for _ in H]
    for i in reversed(range(n)):
        x[i] = [(v-sum(a[i][j]*x[j][m] for j in range(i+1, n)))/a[i][i]
                for m, v in enumerate(a[i][n:])]
    return x


def terms(R, c, e):
    # Общий коэффициент по всем d и разреженный остаток
    n = len(c)
    f, u, v = map(decimal, (FEE, U, V))
    base = 1-f*e
    for row in R:
        yield base, list(enumerate(row)), -f
    for j, t in enumerate(c):
        yield D(0), [(j, D(1))], D(0)
        yield u*base, [(j, D(-1))], -u*f
        yield t, [(j, D(-1)), (j+n, D(1))], D(0)
        yield -t, [(j, D(1)), (j+n, D(1))], D(0)
    yield v*base, [(j, D(-1)) for j in range(n)], -v*f


def system(key, z, forms, mu):
    n = len(z)//2
    total_d = sum(z[n:])
    values = []
    g = [D(0)]*(2*n)
    H = [[D(0)]*(2*n) for _ in g]
    gd = dd = D(0)
    xd = [D(0)]*n
    for k, (offset, row, common) in enumerate(forms):
        slack = offset+common*total_d+sum(a*z[j] for j, a in row)
        check(slack > 0, key, "outside log domain")
        w = D(1)/60 if k < 60 else mu
        values.append((slack, w))
        first = w/slack
        second = first/slack
        if common:
            gd += common*first
            dd += common*common*second
        for i, a in row:
            g[i] += first*a
            t = second*a
            if common:
                xd[i] += common*t
            for j, b in row:
                if j > i:
                    break
                H[i][j] += t*b
    for i in range(n, 2*n):
        g[i] += gd
        for j in range(i+1):
            H[i][j] += xd[j] if j < n else dd
    for i in range(2*n):
        for j in range(i):
            H[j][i] = H[i][j]
    return values, g, H


def step(key, forms, values, direction, dec):
    sd = sum(direction[len(direction)//2:])
    line = []
    t = D(1)
    for (_, row, common), (slack, w) in zip(forms, values, strict=True):
        diff = common*sd+sum(a*direction[j] for j, a in row)
        if diff < 0:
            t = min(t, -D("0.995")*slack/diff)
        line.append((slack, diff, w*diff))

    def derivative(length):
        return sum(v/(a+length*b) for a, b, v in line)

    for trial in range(64):
        if (all(a+t*b > 0 for a, b, _ in line) and derivative(t/2) >= D("0.4")*dec
                and derivative(t) >= -D("0.25")*dec):
            return t, trial+1
        t /= 2
    raise Reject(key, "64 line trials exhausted", "UNKNOWN")


def barrier(key, R, c, e, trace):
    n = len(c)
    z = [D("0.025")]*n
    z += [abs(x-y)+D("0.1") for x, y in zip(z, c)]
    forms = list(terms(R, c, e))
    for k in range(3, 23):
        mu = D(10)**-k
        log: dict = dict(k=k, trials=[])
        trace.append(log)
        for it in range(80):
            values, g, H = system(key, z, forms, mu)
            direction = [r[0] for r in solve(key, H, [[v] for v in g])]
            dec = dot(g, direction)
            log.update(checks=it+1, decrement2=str(dec))
            check(dec >= 0, key, "negative decrement")
            if dec <= mu*D("1e-8"):
                break
            t, trials = step(key, forms, values, direction, dec)
            log["trials"].append(trials)
            z = [x+t*d for x, d in zip(z, direction)]
        else:
            check(False, key, "80 Newton checks exhausted")
    return z[:n], z[n:]


def classify(key, x, d, c, e):
    A = 1-decimal(FEE)*(e+sum(d))
    tol = D("1e-11")
    check(abs(sum(x)-decimal(V)*A) <= tol, key, "inactive total")
    labels = []
    for j, (v, t) in enumerate(zip(x, c)):
        if abs(v) <= tol:
            label = "zero"
        elif abs(v-decimal(U)*A) <= tol:
            check(abs(v-t) > tol, key+(j,), "ambiguous cap")
            label = "cap+" if v > t else "cap-"
        elif abs(v-t) <= tol:
            label = "hold"
        else:
            check(v > t, key+(j,), "interior sale")
            label = "buy"
        labels.append(label)
    return labels


def refine(key, R, c, e, face, x, trace):
    buys, A, fixed = face_basis(key, face, c, e)
    if len(buys) <= 1:
        return [], []
    free, j = buys[:-1], buys[-1]
    fixed[j] = V*A-sum(fixed)
    offsets = [decimal(A+sum(v*r for v, r in zip(fixed, row))) for row in R]
    slopes = [[decimal(row[i]-row[j]) for i in free] for row in R]
    y = [x[i] for i in free]
    n = len(y)
    for _ in range(12):
        gross = [a+dot(row, y) for a, row in zip(offsets, slopes)]
        check(min(gross) > 0, key, "refinement outside log domain")
        cols = list(zip(*[[b/t for b in row] for row, t in zip(slopes, gross)]))
        g = [sum(col)/60 for col in cols]
        H = [[dot(b, d)/60 for b in cols] for d in cols]
        residual = max(map(abs, g))
        trace.append(str(residual))
        if residual <= D("1e-55"):
            inv = solve(key, H, [[D(int(i == k)) for k in range(n)] for i in range(n)])
            return [str(Q(v)) for v in y], [[str(Q(v)) for v in row] for row in inv]
        y = [v+r[0] for v, r in zip(y, solve(key, H, [[v] for v in g]))]
    raise Reject(key, "12 refinement checks exhausted", "UNKNOWN")


def search(key, R, c, e, record):
    record.update(levels=[], residuals=[])
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 64, ROUND_HALF_EVEN
        current = list(map(decimal, c))
        x, d = barrier(key, [list(map(decimal, row)) for row in R], current,
                       decimal(e), record["levels"])
        record.update(primal=list(map(str, x)), auxiliary=list(map(str, d)))
        face = classify(key, x, d, current, decimal(e))
        record["face"] = face
        ctx.prec = 80
        center, inverse = refine(key, R, c, e, face, x, record["residuals"])
        record.update(center=center, inverse=inverse)
