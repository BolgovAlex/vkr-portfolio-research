"""Exact bounds for fixed Kelly cells. No optimization or execution calls."""
import hashlib
import struct
from fractions import Fraction as F
from math import floor, lcm

FEE, V, U = F(3, 10000), F(4, 5), F(1, 10)
SCALE = 10**54
GRID = 10**70


def require(ok, label):
    if not ok:
        raise ValueError(label)


def fixed(k):
    return ("-" if k < 0 else "") + f"{abs(k) // SCALE}.{abs(k) % SCALE:054d}"


def common(v):
    den = lcm(*(x.denominator for x in v))
    return den, [x.numerator * (den // x.denominator) for x in v]


def invdiag(rows, unit):
    """Integer centered Gram, then unpivoted rational LDL^T and triangular solves."""
    columns = list(zip(*rows))
    sums = list(map(sum, columns))
    n = len(columns)
    a = [[60*sum(x*y for x, y in zip(ci, cj)) - si*sj
          for cj, sj in zip(columns, sums)] for ci, si in zip(columns, sums)]
    pivots = []
    for i in range(n):
        for j in range(i+1):
            v = a[i][j] - sum(a[i][k]*a[j][k]*pivots[k] for k in range(j))
            if i == j:
                require(v > 0, "nonpositive LDL pivot")
                pivots.append(F(v))
                a[i][i] = F(1)
            else:
                a[i][j] = v/pivots[j]
    result = []
    for i in range(n):
        z = []
        for j in range(n):
            z.append(int(i == j)-sum(a[j][k]*z[k] for k in range(j)))
        result.append((60*unit)**2*sum(q*q/d for q, d in zip(z, pivots)))
    return result


class Matrix:
    def __init__(self, data):
        require(len(data) == 60 and all(len(r) == 16 for r in data), "shape")
        flat = [x for row in data for x in row]
        self.sha = hashlib.sha256(struct.pack("<960d", *flat)).hexdigest()
        self.unit, raw = common(list(map(F, flat)))
        self.r = [raw[k:k+16] for k in range(0, 960, 16)]
        self.top = 1 + V*max(0, F(max(raw), self.unit))
        self.bottom = 1 + V*min(0, F(min(raw), self.unit))
        self.diag = invdiag(self.r, self.unit)


def haircut(y, i, b, a):
    """Clip the other names then shrink pro rata. Coordinate i is fixed."""
    v = [0 if j == i else min(x, U*a) for j, x in enumerate(y)]
    s = sum(v)
    if s > V*a-b:
        v = [x*(V*a-b)/s for x in v]
    v[i] = b
    return v


def envelope(c, exits, i, b):
    # Minimum turnover at the trial ceiling A=10b, also an impossibility test.
    others = [x for j, x in enumerate(c) if j != i]
    sell = max(sum(max(0, x-b) for x in others), sum(others)-7*b)
    cost = exits+abs(b-c[i])+sell
    return 1-10*b-FEE*cost, cost


def gross_bound(mx, box, capital, upper):
    d, w = common([capital]+[x for pair in box for x in pair])
    a = w[0]*mx.unit
    return d*mx.unit, [a+sum(r*w[1+2*j+int((r > 0) == upper)] for j, r in enumerate(row))
                       for row in mx.r]


class Case:
    def __init__(self, s, case, mx):
        self.mx = mx
        self.ids = s["ids"]
        self.tickers = s["tickers"]
        self.nav = F(s["nav_usd"])
        self.case = case
        keys = self.ids+s["outside"]
        require(len(set(keys)) == len(keys) and set(keys) == set(s["positions"]), "ids")
        require(case["status"] == "PASS" and case["ids"] == self.ids and
                case["sha256"] == mx.sha and case["model"] == s["model"] and
                case["day"] == s["day"] and len(case["rank_minor"]) == 16, "M4")
        self.step = [F(s["positions"][k]["price"])/self.nav for k in keys]
        weights = [d*s["positions"][k]["held"] for k, d in zip(keys, self.step)]
        if case["current"] == "binary64":
            weights = [F(float(x)) for x in weights]
        require(weights == list(map(F, case["current_weights"])), "current or exit")
        self.c, self.exits = weights[:16], sum(weights[16:], F(0))
        self.gmin = mx.bottom-FEE*(sum(weights)+V)
        require(self.gmin > 0 and min(weights) >= 0 and min(self.step) > 0, "domain")
        self.box = [tuple(map(F, p)) for p in case["x_bounds"]]
        self.x = [p[0] for p in self.box]
        al, ah = map(F, case["after_fee"])
        require(0 < al <= ah <= 1 and len(self.box) == 16 and
                all(0 <= l <= h for l, h in self.box), "box")
        self.star_den, self.star = gross_bound(mx, self.box, ah, True)
        dl, gl = gross_bound(mx, self.box, al, False)
        require(min(gl) > 0 and max(self.star) <= mx.top*self.star_den and
                all(a*self.star_den <= b*dl for a, b in zip(gl, self.star)), "G*")
        require(F(case["lambda_bounds"][0]) >= 0 and
                all(F(p[0]) >= 0 for p in case["beta_bounds"]) and
                F(case["h_bounds"][0]) > 0, "KKT signs")

    def turnover(self, y):
        return self.exits + sum(abs(x-c) for x, c in zip(y, self.c))

    def candidate(self, i, b, j):
        if j == -2:
            return haircut(self.c, i, b, 10*b)
        y = self.x.copy()
        y[i] = b
        if j >= 0:
            y[j] = max(0, y[j]+self.x[i]-b)
        a0 = 1-FEE*self.turnover(y)
        extra = max(sum(max(0, x-U*a0) for k, x in enumerate(y) if k != i),
                    sum(y)-V*a0)
        if extra > 0:
            # At most 15 other caps move. Include truncation of all 15 coordinates.
            a = a0-FEE*(extra+F(15, GRID))/(1-15*U*FEE)
            require(V*a >= b, "correction domain")
            y = haircut(y, i, b, a)
            y = [x if k == i else F(floor(x*GRID), GRID) for k, x in enumerate(y)]
        return y

    def evaluate(self, y):
        """Check full constraints, bound mean loss from above with integer arithmetic."""
        a = 1-FEE*self.turnover(y)
        if min(y) < 0 or a <= 0 or max(y) > U*a or sum(y) > V*a:
            return None
        d, w = common(y+[a])
        a0 = w.pop()*self.mx.unit
        scale = d*self.mx.unit
        value = 0
        for row, hi in zip(self.mx.r, self.star):
            gross = a0+sum(r*x for r, x in zip(row, w))
            require(gross > 0, "nonpositive witness G")
            den = gross*self.star_den
            num = hi*scale-den
            # ceil(10^54 (z-z^2/2+z^3/3)), z=num/den, always > -1.
            value -= (-SCALE*num*(6*den*den-3*num*den+2*num*num))//(6*den**3)
        return -((-value)//60)

    def test(self, i, b, focus):
        slack, turn = envelope(self.c, self.exits, i, b)
        require(slack >= 0, "empty boundary")
        attempts, controls, best = {}, {}, None
        for j in [-1]+[k for k in range(16) if i != k]+[-2]:
            label = ("SINGLE" if j == -1 else "CURRENT" if j == -2 else
                     "PAIR:"+self.tickers[j])
            y = self.candidate(i, b, j)
            require(y[i] == b, "wrong boundary")
            val = self.evaluate(y)
            if j == -2:
                require(self.turnover(y) == turn and val is not None, "minimum turnover witness")
            attempts[label] = fixed(val) if val is not None else "INFEASIBLE"
            if val is None:
                continue
            if label == focus or best is None or val < best[0]:
                den, nums = common(y)
                vector = dict(direction=label, den=den, nums=nums)
                if label == focus:
                    require(self.case["face"][j] == self.case["face"][i] == "buy" and
                            y[i] > self.c[i] and y[j] > self.c[j] and
                            y[i]+y[j] == self.x[i]+self.x[j] and
                            all(y[k] == self.x[k] for k in range(16) if k not in (i, j)),
                            "internal transfer")
                    controls = dict(**vector, upper=fixed(val))
                if best is None or val < best[0]:
                    best = val, vector
        require(best is not None and (not focus or controls), "missing control")
        return best, attempts, controls
