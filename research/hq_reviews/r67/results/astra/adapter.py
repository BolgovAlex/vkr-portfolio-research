"""Дискретные потери двух политик на общем наборе сценариев, без ввода-вывода"""

from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction as Q
from typing import NamedTuple

CAPITAL = 100_000
MICRO = 1_000_000
OBJECTS = ("X", "Y", "X_MINUS_Y", "PAIRED")
RISK = ("VAR_USD", "ES_USD", "P10", "P25")
LOG = "MEAN_LOG_BP"
FIELDS = {"scenario", "weight", "x_low", "x_high", "y_low", "y_high"}


class Form(NamedTuple):
    """a*t + b + c/t при t -> +inf, порядок кортежей совпадает с предельным"""

    a: int | Q
    b: Q
    c: int | Q

    def minus(self, other):
        return Form(self.a - other.a, self.b - other.b, self.c - other.c)

    def at(self, t):
        return self.a * t + self.b + Q(self.c, t)

    def endpoint(self):
        if self.a:
            return ("+INF" if self.a > 0 else "-INF"), False
        return str(self.b), self.c == 0


def _constant(size):
    return Form(0, Q(size), 0)


def _positive(value, field):
    if isinstance(value, str):
        try:
            number = Q(value)
            if number > 0:
                return number
        except (ValueError, ZeroDivisionError):
            pass
    raise ValueError(f"{field} INVALID_POSITIVE_RATIONAL")


def _nav(row, side, location):
    lo, hi = row[side + "_low"], row[side + "_high"]
    if lo is None and hi is None:
        return Form(0, Q(0), 1), Form(1, Q(0), 0)
    if lo is None or hi is None:
        raise ValueError(f"{location} {side} SINGLE_NONE")
    if type(lo) is not int or type(hi) is not int or not 0 < lo <= hi:
        raise ValueError(f"{location} {side} INVALID_NAV_MICRO_USD")
    return _constant(Q(lo, MICRO)), _constant(Q(hi, MICRO))


def _read(rows, alpha):
    level = _positive(alpha, "alpha")
    if level >= 1:
        raise ValueError("alpha OUT_OF_RANGE")
    if not isinstance(rows, list) or not rows:
        raise ValueError("rows EMPTY_OR_NOT_LIST")
    data = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not FIELDS <= row.keys():
            raise ValueError(f"rows[{i}] MISSING_FIELDS")
        key = row["scenario"]
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"rows[{i}] INVALID_SCENARIO")
        if key in data:
            raise ValueError(f"rows[{i}] {key} DUPLICATE_SCENARIO")
        place = f"rows[{i}] {key}"
        data[key] = (_positive(row["weight"], place + " weight"),
                     _nav(row, "x", place), _nav(row, "y", place))
    if sum(item[0] for item in data.values()) != 1:
        raise ValueError("weight SUM_NOT_ONE")
    return level, dict(sorted(data.items()))


def _mass(data, obj):
    sides = {"X": (1,), "Y": (2,)}.get(obj, (1, 2))
    exact = free = Q(0)
    for item in data.values():
        if all(item[j][0] == item[j][1] for j in sides):
            exact += item[0]
        if any(item[j][1].a for j in sides):
            free += item[0]
    return dict(known=str(exact), interval=str(1 - exact - free),
                unrestricted=str(free), unknown=str(1 - exact))


def _risk(loss, weights, alpha):
    """Одна сортировка и точное деление массы всей группы на квантиле"""
    cumulative = Q(0)
    for key in sorted(loss, key=loss.get):
        cumulative += weights[key]
        if cumulative >= alpha:
            cutoff = loss[key]
            break
    else:
        raise ArithmeticError("QUANTILE_MASS")

    def mass(predicate):
        return sum((weights[k] for k, size in loss.items() if predicate(size)), Q(0))

    above = mass(lambda z: z > cutoff)
    boundary = mass(lambda z: z == cutoff)
    portion = (1 - alpha - above) / boundary
    used = {k: weights[k] * (1 if z > cutoff else portion if z == cutoff else 0)
            for k, z in loss.items()}
    average = Form(*(sum(used[k] * z[j] for k, z in loss.items()) / (1 - alpha)
                     for j in range(3)))
    risk = {"VAR_USD": cutoff, "ES_USD": average,
            "P10": _constant(mass(lambda z: z > _constant(10_000))),
            "P25": _constant(mass(lambda z: z > _constant(25_000)))}
    tail = dict(above=str(above), at_var=str(boundary), fraction_at_var=str(portion),
                selected={k: str(v) for k, v in used.items()})
    return risk, tail


def _log_bounds(ratio):
    """Два соседних десятичных ограждения правильно округленного ln"""
    if ratio == 1:
        return Q(0), Q(0)
    n, d = Decimal(ratio.numerator), Decimal(ratio.denominator)
    down = Context(prec=70, rounding=ROUND_FLOOR)
    up = Context(prec=70, rounding=ROUND_CEILING)
    return (Q(down.next_minus(down.ln(down.divide(n, d)))),
            Q(up.next_plus(up.ln(up.divide(n, d)))))


def _growth(nav, weights):
    if any(v.a for v in nav.values()):
        return "+INF"
    if any(v.c for v in nav.values()):
        return "-INF"
    lower = upper = Q(0)
    for key, size in nav.items():
        lo, hi = _log_bounds(size.b / CAPITAL)
        lower += 10_000 * weights[key] * lo
        upper += 10_000 * weights[key] * hi
    return lower, upper


def _gap(x, y):
    if isinstance(x, str):
        return x
    if isinstance(y, str):
        return "+INF" if y == "-INF" else "-INF"
    return x[0] - y[1], x[1] - y[0]


def _endpoint(value):
    if isinstance(value, Form):
        return value.endpoint()
    if isinstance(value, str):
        return value, False
    lo, hi = value
    rounded = format((lo + hi) / 2, ".24f")
    if max(abs(Q(rounded) - v) for v in (lo, hi)) > Q(1, 10**22):
        raise ArithmeticError("LOG_ERROR_BP")
    return rounded, True


def _profile(data, alpha, sign):
    # sign=0 дает минимум потери X и максимум потери Y
    weights = {k: row[0] for k, row in data.items()}
    x = {k: row[1][1 - sign] for k, row in data.items()}
    y = {k: row[2][sign] for k, row in data.items()}
    start = _constant(CAPITAL)
    losses = {"X": {k: start.minus(x[k]) for k in data},
              "Y": {k: start.minus(y[k]) for k in data},
              "PAIRED": {k: y[k].minus(x[k]) for k in data}}
    values, tails = {}, {}
    for obj, loss in losses.items():
        values[obj], tails[obj] = _risk(loss, weights, alpha)
    diff = {m: values["X"][m].minus(values["Y"][m]) for m in RISK}
    values["X_MINUS_Y"] = diff
    gx, gy = _growth(x, weights), _growth(y, weights)
    values["X"][LOG], values["Y"][LOG], diff[LOG] = gx, gy, _gap(gx, gy)

    # Одно конечное заполнение в области неизменного порядка и формулы для предела
    largest = max(v.b for row in data.values() for ends in row[1:] for v in ends)
    t = 10**8 + 10 * (CAPITAL + int(largest) + 1)
    fill = {k: dict(x_usd=str(x[k].at(t)), y_usd=str(y[k].at(t)),
                    weight=str(weights[k])) for k in data}
    expressions = {obj: {m: list(map(str, metrics[m])) for m in RISK}
                   for obj, metrics in values.items()}
    return values, dict(t=t, fill=fill, tail=tails, coefficients=expressions)


def analyze(rows, alpha) -> dict:
    """Точные границы для декартова произведения допустимых конечных капиталов"""
    try:
        level, data = _read(rows, alpha)
    except ValueError as exc:
        return {"status": "STOP", "issues": [str(exc)], "rows": []}

    mass = {obj: _mass(data, obj) for obj in OBJECTS}
    results, details = [], []
    try:
        left, witness_l = _profile(data, level, 0)
        right, witness_r = _profile(data, level, 1)
        for obj in OBJECTS:
            for metric in left[obj]:
                a, b = left[obj][metric], right[obj][metric]
                if (obj == "Y") != (metric == LOG):
                    a, b = b, a
                lo, lc = _endpoint(a)
                hi, hc = _endpoint(b)
                # При положительных весах рост строг по каждому NAV
                exact = (mass[obj]["unknown"] == "0" if metric == LOG
                         else lc and hc and a == b)
                results.append(dict(object=obj, metric=metric, lo=lo, hi=hi,
                                    lo_closed=lc, hi_closed=hc))
                details.append(dict(object=obj, metric=metric, bounds_status="OK",
                                    exact_status="OK" if exact else "UNKNOWN"))
    except ArithmeticError as exc:
        return {"status": "UNKNOWN", "issues": [str(exc)], "rows": [], "mass": mass}
    return dict(status="OK", rows=results, details=details, mass=mass,
                profiles={"X_HIGH_Y_LOW": witness_l, "X_LOW_Y_HIGH": witness_r})
