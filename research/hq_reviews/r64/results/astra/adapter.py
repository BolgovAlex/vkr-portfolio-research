"""Одна статическая оценка фиксированного вложения, без состояния счета и файлов"""

from datetime import date
from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction as Q
import re
from typing import NamedTuple

METHODS = ("history", "boosted_market")
MODES = ("separate", "once")
FEE = Q(3, 10_000)
A = 1 / (1 + Q(4, 5) * FEE)
SCALE = 10**48
PLACES = 24
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


class Band(NamedTuple):
    """Целые концы в единицах 10^-48 базисного пункта"""
    lo: int
    hi: int

    def plus(self, other):
        return Band(self.lo + other.lo, self.hi + other.hi)

    def minus(self, other):
        return Band(self.lo - other.hi, self.hi - other.lo)

    def scale(self, factor):
        n, d = factor.numerator, factor.denominator
        a, b = sorted((self.lo * n, self.hi * n))
        return Band(a // d, -(-b // d))

    def absolute(self):
        return Band(max(0, self.lo, -self.hi), max(-self.lo, self.hi))

    def sign(self):
        if self.lo > 0:
            return "+"
        if self.hi < 0:
            return "-"
        return "0" if self.lo == self.hi else "UNKNOWN"

    def show(self, places=PLACES):
        unit = 10**(48 - places)
        v = round(Q(self.lo + self.hi, 2 * unit))
        if max(v * unit - self.lo, self.hi - v * unit) > unit:
            raise ArithmeticError("PRECISION_UNKNOWN")
        return ("-" if v < 0 else "") + f"{abs(v) // 10**places}.{abs(v) % 10**places:0{places}d}"


ZERO = Band(0, 0)


def total(bands):
    lo = hi = 0
    for v in bands:
        lo += v.lo
        hi += v.hi
    return Band(lo, hi)


def log_bp(x):
    """Монотонность ln и два соседних числа вокруг корректного округления"""
    if x == 1:
        return ZERO
    if x <= 0:
        raise ValueError("NONPOSITIVE_GROSS")
    n, d = Decimal(x.numerator), Decimal(x.denominator)
    down, up = Context(prec=72, rounding=ROUND_FLOOR), Context(prec=72, rounding=ROUND_CEILING)
    lo = down.next_minus(down.ln(down.divide(n, d)))
    hi = up.next_plus(up.ln(up.divide(n, d)))
    a, b = Q(lo) * 10_000 * SCALE, Q(hi) * 10_000 * SCALE
    return Band(a.numerator // a.denominator, -(-b.numerator // b.denominator))


ENTRY = log_bp(A)


class Issue(Exception):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(key, reason)
        self.reply = dict(status=status, issues=[dict(key=key, reason=reason)])


def present(v, key):
    if v is None or v == "" or v == "UNKNOWN":
        raise Issue(key, "MISSING", "UNKNOWN")
    return v


def vector(v, key, n):
    if not isinstance(present(v, key), list) or len(v) != n:
        raise Issue(key, f"EXPECTED_LIST_{n}")
    return v


def parse(v, key):
    if not isinstance(present(v, key), str) or not NUMBER.fullmatch(v):
        raise Issue(key, "DECIMAL_STRING")
    try:
        x = Decimal(v)
        if abs(x.adjusted()) > 999 or len(x.as_tuple().digits) > 1000:
            raise Issue(key, "OUTSIDE_CSV_PRECISION", "UNKNOWN")
        return Q(x)
    except ArithmeticError:
        raise Issue(key, "DECIMAL_STRING") from None


def decode(request):
    if not isinstance(request, dict):
        raise Issue("request", "EXPECTED_DICT")
    for field in ("signal", "method", "interp", "ids", "matrix"):
        present(request.get(field), field)
    try:
        if date.fromisoformat(request["signal"]).isoformat() != request["signal"]:
            raise ValueError
    except (TypeError, ValueError):
        raise Issue("signal", "ISO_DATE") from None
    if request["method"] not in METHODS:
        raise Issue("method", "BAD_METHOD")
    if request["interp"] not in MODES:
        raise Issue("interp", "BAD_INTERPOLATION")
    ids = vector(request["ids"], "ids", 16)
    for i, sid in enumerate(ids, 1):
        if not isinstance(present(sid, f"ids/{i}"), str) or not sid.strip() or sid != sid.strip():
            raise Issue(f"ids/{i}", "BAD_ID")
    if len(set(ids)) != 16:
        raise Issue("ids", "DUPLICATE_ID")
    matrix, gross = [], []
    for s, row in enumerate(vector(request["matrix"], "matrix", 60), 1):
        key = f"matrix/{s}"
        values = tuple(parse(v, f"{key}/{k}") for k, v in zip(ids, vector(row, key, 16)))
        x = 1 + sum(values, Q()) / 20
        if x <= 0:
            raise Issue(key, "NONPOSITIVE_GROSS")
        matrix.append(values)
        gross.append(x)
    return matrix, gross


def levels(gross):
    growth = total(log_bp(x) for x in gross).scale(Q(1, len(gross)))
    mean = log_bp(sum(gross, Q()) / len(gross))
    drag = ZERO if min(gross) == max(gross) else mean.minus(growth)
    return dict(growth=growth.plus(ENTRY), mean=mean.plus(ENTRY), drag=drag,
                entry=ENTRY, free_growth=growth, free_mean=mean)


def process(request) -> dict:
    try:
        _, gross = decode(request)
        values = levels(gross)
        return dict(status="OK", issues=[],
                    **{k + "_bp": v.show() for k, v in values.items()},
                    signs={k: v.sign() for k, v in values.items()})
    except Issue as e:
        return e.reply
    except ArithmeticError:
        return dict(status="UNKNOWN", issues=[dict(key="matrix", reason="PRECISION_UNKNOWN")])
