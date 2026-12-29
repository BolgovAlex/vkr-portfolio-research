"""Точные границы разности и отношения конечных оценок"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction as Q

PAIRS = ("B-M", "B-H", "H-M")
TARGETS = {"EQUAL": Q(1), "LEFT": Q(201, 200), "RIGHT": Q(200, 201)}
FEES = (0, 3, 5, 10, 25, 50)
DISCOUNTS = (0, 10, 50, 100, 500)
B_MAX = Q(max(DISCOUNTS))


def loss(b, f):
    return 1-(1-Q(b)/10000)*(1-Q(f)/10000)


def discount(z, f):
    return (10000*Q(z)-f)/(1-Q(f)/10000)


Z_MAX = loss(B_MAX, max(FEES))


@dataclass(frozen=True)
class Book:
    nav: int | Q
    stocks: int | Q

    def __post_init__(self):
        if not (self.nav > 0 and 0 <= self.stocks <= self.nav):
            raise ValueError("Недопустимая конечная оценка")

    @property
    def share(self):
        return Q(self.stocks, self.nav)

    def value(self, z):
        return self.nav-self.stocks*Q(z)


def log_bp(ratio):
    with localcontext() as ctx:
        ctx.prec = 48
        value = Decimal(ratio.numerator)/Decimal(ratio.denominator)
        return format(10000*value.ln(), ".10f")


def classify(left, right):
    if left is None or right is None:
        return "UNKNOWN", "UNKNOWN"
    order = "LEFT" if left > right else "RIGHT" if right > left else "EQUAL"
    if min(left, right) <= 0:
        return order, "UNKNOWN"
    if 200*left >= 201*right:
        return order, "LEFT"
    if 201*left <= 200*right:
        return order, "RIGHT"
    return order, "SMALL"


def root(left, right, target):
    """Решаем A - z D = 0, пороги отношения применимы при положительных оценках"""
    t = TARGETS[target]
    if left is None or right is None:
        return dict(target=target, status="UNKNOWN", z=None, a_micro=None, d_micro=None,
                    location="UNKNOWN", reason="MISSING_COMPONENT")
    a = left.nav-t*right.nav
    d = left.stocks-t*right.stocks
    z = None
    if not d:
        status, reason = ("NONE", "PARALLEL") if a else ("ALL", "IDENTITY")
    elif not 0 <= a/d <= 1:
        status, reason = "NONE", "OUTSIDE_UNIT"
    elif target != "EQUAL" and min(left.value(a/d), right.value(a/d)) <= 0:
        status, reason = "NONE", "UNDEFINED_RATIO"
    else:
        status, reason, z = "ROOT", "", a/d
    location = status if z is None else ("IN_SCOPE" if z <= Z_MAX else "DIAGNOSTIC")
    return dict(target=target, status=status, z=z, a_micro=a, d_micro=d,
                location=location, reason=reason)


def map_root(r, fee):
    z = r["z"]
    b = discount(z, fee) if z is not None else None
    if b is None:
        location = r["status"]
    elif b < 0:
        location = "BELOW_ZERO"
    elif b > B_MAX:
        location = "ABOVE_500"
    else:
        location = "IN_SCOPE"
    return dict(target=r["target"], f=fee, status=r["status"], z=z, b=b, location=location,
                distance_b=None if b is None else max(Q(0), -b, b-B_MAX))


def partition(cuts, evaluate):
    """Сначала точки и открытые промежутки, затем объединение одинаковых соседей"""
    points = sorted(set(cuts))
    pieces = []

    def add(lo, hi, closed):
        witness = (lo+hi)/2
        state = evaluate(witness)
        if pieces and pieces[-1]["state"] == state:
            pieces[-1].update(hi=hi, hi_included=int(closed))
        else:
            pieces.append(dict(lo=lo, hi=hi, lo_included=int(closed), hi_included=int(closed),
                               witness=witness, state=state))

    for i, x in enumerate(points):
        if i:
            add(points[i-1], x, False)
        add(x, x, True)
    return [dict(lo=r["lo"], hi=r["hi"], lo_included=r["lo_included"],
                 hi_included=r["hi_included"], witness=r["witness"], **r["state"]) for r in pieces]


def intervals(left, right, roots, fee=None):
    """При заданной комиссии делим ось b, иначе полную ось z"""
    if fee is None:
        cuts = [Q(0), Z_MAX, Q(1)]
    else:
        cuts = [Q(0), B_MAX]
    for r in roots:
        if r["z"] is not None:
            v = r["z"] if fee is None else discount(r["z"], fee)
            if 0 <= v <= (1 if fee is None else B_MAX):
                cuts.append(v)

    def evaluate(x):
        z = x if fee is None else loss(x, fee)
        area = "IN_SCOPE" if z <= Z_MAX else "DIAGNOSTIC"
        if left is None or right is None:
            return dict(status="UNKNOWN", order="UNKNOWN", band="UNKNOWN",
                        contact="UNKNOWN", area=area)
        a, b = left.value(z), right.value(z)
        order, band = classify(a, b)
        contact = [key for key, t in TARGETS.items()
                   if a == t*b and (key == "EQUAL" or band != "UNKNOWN")]
        return dict(status="OK" if band != "UNKNOWN" else "UNKNOWN", order=order, band=band,
                    contact="|".join(contact), area=area)

    return partition(cuts, evaluate)


def nearest(left, right, r):
    """Минимум расстояния логарифмов и абсолютной разности отношений"""
    entry: dict = dict(target=r["target"], status="UNKNOWN", b=None, f=None, z=None,
                       numerator_micro=None, denominator_micro=None, ratio_distance=None,
                       log_distance_bp=None, factor=None)
    if left is None or right is None:
        return entry
    t = TARGETS[r["target"]]
    points = [(Q(0), 0), (B_MAX, max(FEES))]
    if r["location"] == "IN_SCOPE":
        points.extend((discount(r["z"], f), f) for f in FEES
                      if 0 <= discount(r["z"], f) <= B_MAX)

    def factor(point):
        z = loss(*point)
        relative = left.value(z)/(t*right.value(z))
        return max(relative, 1/relative)

    b, f = min(points, key=factor)
    z = loss(b, f)
    a, d = abs(left.value(z)-t*right.value(z)), right.value(z)
    ratio = factor((b, f))
    entry.update(status="OK", b=b, f=f, z=z, numerator_micro=a, denominator_micro=d,
                 ratio_distance=a/d, log_distance_bp=log_bp(ratio), factor=ratio)
    return entry


def orders(books, roots):
    """Полный порядок трех книг при одном z, включая ничьи"""
    cuts = [Q(0), Z_MAX, Q(1)]
    cuts.extend(r["z"] for r in roots if r["target"] == "EQUAL" and r["z"] is not None)

    def evaluate(z):
        area = "IN_SCOPE" if z <= Z_MAX else "DIAGNOSTIC"
        if None in books.values():
            return dict(area=area, status="UNKNOWN", order="UNKNOWN", leaders="UNKNOWN")
        groups = {}
        for m, book in sorted(books.items()):
            groups.setdefault(book.value(z), []).append(m)
        ranking = ["=".join(groups[v]) for v in sorted(groups, reverse=True)]
        return dict(area=area, status="OK", order=">".join(ranking), leaders=ranking[0])

    return partition(cuts, evaluate)
